import io
import json
import re
import shutil
import zipfile
from pathlib import Path

import fitz  # PyMuPDF
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload

from app.config import PAGE_CACHE_DIR, UPLOADS_DIR
from app.database import get_db
from app.models import Assignment, Course, RubricCriterion, StudentRoster, Submission, SubmissionScore
from app.services.code_runner import extract_and_run_csharp
from app.services.excel_exporter import (
    build_gradebook_xlsx,
    build_sap_all_students_zip,
    build_sap_student_workbook_xlsx,
)
from app.services.file_validator import validate_submission_filename
from app.services.gemini_grader import grade_code_with_gemini, grade_with_gemini
from app.services.pdf_processor import process_pdf
from app.services.sap_calculator import (
    WEIGHTS as SAP_WEIGHTS,
    check_sap_user_match,
    get_template,
    list_template_summaries,
)
from app.services.sap_pdf_analyzer import analyze_sap_pdf

router = APIRouter(prefix="/api", tags=["Submissions"])

SAP_TEMPLATE_KEYS = {t["key"] for t in list_template_summaries()}


def _is_sap_assignment(assignment: Assignment) -> bool:
    return (assignment.title or "").strip() in SAP_TEMPLATE_KEYS


def _render_pdf_cache(pdf_bytes: bytes, submission_id: int, dpi: int = 120) -> int:
    out_dir = PAGE_CACHE_DIR / f"submission_{submission_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    total = len(doc)
    for idx in range(total):
        page = doc.load_page(idx)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
        pix.save(str(out_dir / f"page_{idx + 1:02d}.jpg"))
    doc.close()
    return total


def _calc_total_and_penalty(raw_total: float, rules_json: str, validation: dict, is_late: bool) -> tuple[float, float]:
    try:
        rules = json.loads(rules_json or "[]")
    except json.JSONDecodeError:
        rules = []

    penalty_total = 0.0
    for r in rules:
        name = r.get("rule")
        triggered = (
            (name == "wrong_filename" and not validation.get("regex_valid", True))
            or (name == "wrong_extension" and not validation.get("ext_valid", True))
            or (name == "late" and is_late)
        )
        if triggered:
            val = float(r.get("value", 0))
            if r.get("type") == "percent":
                penalty_total += raw_total * (val / 100.0)
            else:
                penalty_total += val

    final = max(0.0, round(raw_total - penalty_total, 2))
    return round(penalty_total, 2), final


def _register_pdf_submission(
    db: Session,
    assignment: Assignment,
    safe_name: str,
    dest: Path,
    is_late: bool,
) -> dict:
    val = validate_submission_filename(
        filename=safe_name,
        allowed_ext=assignment.course.allowed_ext,
        filename_regex=assignment.course.filename_regex,
        penalty_rules_json=assignment.penalty_rules_json,
        is_late=is_late,
    )

    sub = Submission(
        assignment_id=assignment.id,
        nim=val["extracted"]["nim"],
        student_name=val["extracted"]["student_name"],
        class_name=val["extracted"]["class_name"],
        original_filename=safe_name,
        stored_path=str(dest),
        is_late=is_late,
        auto_penalty_note=val["note"],
        status="pending",
    )
    db.add(sub)
    db.flush()
    return {"id": sub.id, "filename": safe_name, "validation": val}


@router.get("/assignments/{assignment_id}/submissions")
def list_submissions(assignment_id: int, db: Session = Depends(get_db)):
    return (
        db.query(Submission)
        .options(selectinload(Submission.scores))
        .filter(Submission.assignment_id == assignment_id)
        .order_by(Submission.id.desc())
        .all()
    )


@router.post("/assignments/{assignment_id}/upload")
async def upload_submissions(
    assignment_id: int,
    files: list[UploadFile] = File(...),
    is_late: bool = Form(False),
    db: Session = Depends(get_db),
):
    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.course))
        .filter(Assignment.id == assignment_id)
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=404, detail="Tugas tidak ditemukan.")

    save_dir = UPLOADS_DIR / f"assignment_{assignment_id}"
    save_dir.mkdir(parents=True, exist_ok=True)
    is_sap = _is_sap_assignment(assignment)

    created = []
    for f in files:
        safe_name = Path(f.filename or "submission.pdf").name
        dest = save_dir / safe_name
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out)

        # Untuk modul SAP: jika user mengupload file .zip berisi kumpulan PDF praktikan,
        # ekstrak otomatis setiap PDF menjadi submission terpisah di antrean.
        if is_sap and dest.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(dest, "r") as zf:
                    pdf_members = [
                        m for m in zf.namelist()
                        if m.lower().endswith(".pdf") and "__macosx/" not in m.lower() and not Path(m).name.startswith(".")
                    ]
                    if not pdf_members:
                        raise HTTPException(status_code=400, detail=f"Tidak ada file .pdf di dalam ZIP '{safe_name}'.")
                    for member in pdf_members:
                        pdf_name = Path(member).name
                        pdf_dest = save_dir / pdf_name
                        with zf.open(member) as src, pdf_dest.open("wb") as out_pdf:
                            shutil.copyfileobj(src, out_pdf)
                        created.append(_register_pdf_submission(db, assignment, pdf_name, pdf_dest, is_late))
                dest.unlink(missing_ok=True)
                continue
            except zipfile.BadZipFile:
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=400, detail=f"File ZIP '{safe_name}' rusak atau tidak valid.")

        created.append(_register_pdf_submission(db, assignment, safe_name, dest, is_late))

    db.commit()
    return {"uploaded": len(created), "items": created}


@router.post("/submissions/{submission_id}/grade")
def grade_submission(submission_id: int, expected_identity: str | None = None, db: Session = Depends(get_db)):
    sub = (
        db.query(Submission)
        .options(selectinload(Submission.scores))
        .filter(Submission.id == submission_id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=404, detail="Submission tidak ditemukan.")

    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.course), selectinload(Assignment.criteria))
        .filter(Assignment.id == sub.assignment_id)
        .first()
    )
    if not assignment or not assignment.criteria:
        raise HTTPException(status_code=400, detail="Kriteria rubrik belum diisi.")

    # --- Cabang otomatis SAP (kalkulator deterministik A-F + cek roster User ID SAP) ---
    if _is_sap_assignment(assignment) and Path(sub.stored_path).suffix.lower() == ".pdf":
        pdf_bytes = Path(sub.stored_path).read_bytes()
        sap_res = analyze_sap_pdf(
            pdf_bytes=pdf_bytes,
            filename=sub.original_filename,
            template_key=assignment.title.strip(),
            assume_explanation_ok=False,
        )
        page_count = _render_pdf_cache(pdf_bytes, sub.id)

        nim_to_check = (sub.nim or sap_res.get("detected_nim") or "").strip()
        detected_sap = (expected_identity or sap_res.get("primary_sap_user_id") or "").strip()
        penalty_notes = []
        if not sap_res["filename_check"]["filename_ok"]:
            penalty_notes.append("Format nama file tidak sesuai aturan (-7)")
        if sap_res.get("non_fullscreen_pages"):
            pages_str = ", ".join(str(p) for p in sap_res["non_fullscreen_pages"])
            penalty_notes.append(f"SS tidak full screen: Hal {pages_str} (-1)")

        penalty_score = float(sap_res.get("suggested_penalty") or 0.0)
        if sub.is_late:
            penalty_score += 5.0
            penalty_notes.append("Terlambat (-5)")

        roster_msg = ""
        if nim_to_check:
            sub.nim = nim_to_check
            student = (
                db.query(StudentRoster)
                .filter(StudentRoster.course_id == assignment.course_id, StudentRoster.nim == nim_to_check)
                .first()
            )
            if student:
                expected_id = (
                    getattr(student, "external_id", None)
                    or getattr(student, "sap_user_id", None)
                    or getattr(student, "external_user_id", None)
                )
                chk = check_sap_user_match(expected_id, detected_sap)
                sub.student_name = getattr(student, "full_name", None) or getattr(student, "name", None) or sub.student_name
                sub.class_name = student.class_name or sub.class_name
                roster_msg = chk.get("message") or ""
                if chk.get("is_mismatch"):
                    penalty_notes.insert(0, roster_msg)

        db.query(SubmissionScore).filter(SubmissionScore.submission_id == sub.id).delete()

        items = get_template(assignment.title.strip())
        sorted_criteria = sorted(assignment.criteria, key=lambda x: x.order_index)
        calc = sap_res["calculation"]
        breakdown_by_idx = {b["index"]: b for b in calc.get("breakdown", [])}
        counts_by_idx = {int(r.get("index", -1)): r for r in sap_res.get("rows", [])}

        for idx, crit in enumerate(sorted_criteria):
            b = breakdown_by_idx.get(idx)
            score_val = float(b["score"]) if b else 0.0
            item_counts = counts_by_idx.get(idx, {})
            if idx < len(items) and items[idx].get("is_feedback"):
                reason = f"Feedback: {sap_res['suggested_feedback_score']:g} / {items[idx]['nilai_maks']:g}"
            else:
                parts = [
                    f"{k}:{int(item_counts.get(k, 0))}"
                    for k in ("A", "B", "C", "D", "E", "F")
                    if int(item_counts.get(k, 0)) > 0
                ]
                note = item_counts.get("note") or ""
                reason = " · ".join(filter(None, [", ".join(parts) or "Kosong", note]))

            db.add(
                SubmissionScore(
                    submission_id=sub.id,
                    criterion_id=crit.id,
                    ai_score=score_val,
                    ai_reason=reason,
                    final_score=score_val,
                )
            )

        raw_total = float(calc["raw_total"])
        final_score = max(0.0, round(raw_total - penalty_score, 2))
        summary = sap_res.get("summary") or ""
        if roster_msg:
            summary = f"{summary} [{roster_msg}]".strip()

        ai_raw = {
            "fullscreen_all_ok": len(sap_res.get("non_fullscreen_pages") or []) == 0,
            "fullscreen_issue_pages": sap_res.get("non_fullscreen_pages") or [],
            "detected_identities": sap_res.get("detected_sap_user_ids") or [],
            "overall_summary": summary,
        }
        sub.ai_raw_json = json.dumps(ai_raw, ensure_ascii=False)
        sub.auto_penalty_score = round(penalty_score, 2)
        sub.auto_penalty_note = " · ".join(penalty_notes) or None
        sub.final_score = final_score
        sub.status = "graded"
        db.commit()

        return {
            "submission_id": sub.id,
            "page_count": page_count,
            "raw_total": round(raw_total, 2),
            "auto_penalty_score": sub.auto_penalty_score,
            "final_score": final_score,
            "ai_result": ai_raw,
        }

    # --- Alur standar (Alpro C# & mata kuliah non-SAP lainnya) ---
    is_code_task = assignment.course.task_type == "code" or Path(sub.stored_path).suffix.lower() in {".zip", ".cs"}

    criteria_payload = [
        {"id": c.id, "name": c.name, "max_score": c.max_score, "ai_guideline": c.ai_guideline}
        for c in sorted(assignment.criteria, key=lambda x: x.order_index)
    ]

    if is_code_task:
        run_data = extract_and_run_csharp(sub.stored_path, sub.id)
        page_count = len(run_data["laprak_image_paths"])
        result = grade_code_with_gemini(
            source_code=run_data["source_code"],
            run_result=run_data,
            course_name=assignment.course.name,
            assignment_title=assignment.title,
            instructions=assignment.instructions,
            answer_key=assignment.answer_key,
            criteria=criteria_payload,
        )
    else:
        pdf_data = process_pdf(sub.stored_path, sub.id)
        page_count = pdf_data["page_count"]
        result = grade_with_gemini(
            image_paths=pdf_data["image_paths"],
            extracted_text=pdf_data["extracted_text"],
            course_name=assignment.course.name,
            assignment_title=assignment.title,
            instructions=assignment.instructions,
            answer_key=assignment.answer_key,
            criteria=criteria_payload,
            expected_identity=expected_identity,
        )

    db.query(SubmissionScore).filter(SubmissionScore.submission_id == sub.id).delete()

    weight_map = {c.id: c.weight for c in assignment.criteria}
    raw_total = 0.0
    for sc in result.criteria_scores:
        db.add(
            SubmissionScore(
                submission_id=sub.id,
                criterion_id=sc.criterion_id,
                ai_score=sc.suggested_score,
                ai_reason=sc.reason,
                final_score=sc.suggested_score,
            )
        )
        raw_total += sc.suggested_score * weight_map.get(sc.criterion_id, 1.0)

    val = validate_submission_filename(
        filename=sub.original_filename,
        allowed_ext=assignment.course.allowed_ext,
        filename_regex=assignment.course.filename_regex,
        penalty_rules_json=assignment.penalty_rules_json,
        is_late=sub.is_late,
    )
    penalty_score, final_score = _calc_total_and_penalty(raw_total, assignment.penalty_rules_json, val, sub.is_late)

    sub.ai_raw_json = result.model_dump_json()
    sub.auto_penalty_score = penalty_score
    sub.final_score = final_score
    sub.status = "graded"
    db.commit()

    return {
        "submission_id": sub.id,
        "page_count": page_count,
        "raw_total": round(raw_total, 2),
        "auto_penalty_score": penalty_score,
        "final_score": final_score,
        "ai_result": result.model_dump(),
    }


class ScoreOverride(BaseModel):
    criterion_id: int
    final_score: float
    override_note: str | None = None
    sap_counts: dict[str, int] | None = None


class ReviewPayload(BaseModel):
    scores: list[ScoreOverride]
    assistant_note: str | None = None
    penalty_score: float | None = None


@router.patch("/submissions/{submission_id}/review")
def review_submission(submission_id: int, payload: ReviewPayload, db: Session = Depends(get_db)):
    sub = db.query(Submission).options(selectinload(Submission.scores)).filter(Submission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission tidak ditemukan.")

    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.course), selectinload(Assignment.criteria))
        .filter(Assignment.id == sub.assignment_id)
        .first()
    )
    weight_map = {c.id: c.weight for c in assignment.criteria}
    score_map = {s.criterion_id: s for s in sub.scores}
    is_sap = _is_sap_assignment(assignment)
    sap_template_items = get_template(assignment.title.strip()) if is_sap else []
    sorted_criteria = sorted(assignment.criteria, key=lambda x: x.order_index)
    crit_idx_map = {c.id: idx for idx, c in enumerate(sorted_criteria)}

    for item in payload.scores:
        if item.criterion_id in score_map:
            row = score_map[item.criterion_id]
            if is_sap and item.sap_counts is not None:
                idx = crit_idx_map.get(item.criterion_id, -1)
                tpl = sap_template_items[idx] if 0 <= idx < len(sap_template_items) else None
                if tpl and not tpl.get("is_feedback") and int(tpl.get("jumlah_ss", 0)) > 0:
                    jumlah_ss = int(tpl["jumlah_ss"])
                    nilai_maks = float(tpl["nilai_maks"])
                    cleaned = {k: max(0, int(item.sap_counts.get(k, 0) or 0)) for k in ("A", "B", "C", "D", "E", "F")}
                    per_ss = nilai_maks / jumlah_ss
                    calc_score = sum(per_ss * SAP_WEIGHTS[k] * cleaned[k] for k in SAP_WEIGHTS)
                    row.final_score = round(min(calc_score, nilai_maks), 2)

                    # Pertahankan catatan penjelasan AI asli di belakang pemisah " · "
                    orig_reason = (row.ai_reason or "").strip()
                    note_part = ""
                    if " · " in orig_reason:
                        note_part = orig_reason.split(" · ", 1)[1].strip()
                    elif orig_reason and not orig_reason.startswith(("A:", "B:", "C:", "D:", "E:", "F:", "Kosong")):
                        note_part = orig_reason
                    parts = [f"{k}:{cleaned[k]}" for k in ("A", "B", "C", "D", "E", "F") if cleaned[k] > 0]
                    row.ai_reason = " · ".join(filter(None, [", ".join(parts) or "Kosong", note_part]))
                    row.override_note = item.override_note
                    continue

            row.final_score = item.final_score
            row.override_note = item.override_note

    raw_total = sum((s.final_score or 0.0) * weight_map.get(s.criterion_id, 1.0) for s in sub.scores)

    if payload.penalty_score is not None:
        # Override penalti manual dari panel Review kanan (SAP maupun matkul lain)
        penalty_score = max(0.0, round(float(payload.penalty_score), 2))
        final_score = max(0.0, round(raw_total - penalty_score, 2))
    elif _is_sap_assignment(assignment):
        # Pertahankan penalti SAP (-7 nama / -1 no full / -5 telat) saat review disimpan ulang
        penalty_score = float(sub.auto_penalty_score or 0.0)
        final_score = max(0.0, round(raw_total - penalty_score, 2))
    else:
        val = validate_submission_filename(
            filename=sub.original_filename,
            allowed_ext=assignment.course.allowed_ext,
            filename_regex=assignment.course.filename_regex,
            penalty_rules_json=assignment.penalty_rules_json,
            is_late=sub.is_late,
        )
        penalty_score, final_score = _calc_total_and_penalty(raw_total, assignment.penalty_rules_json, val, sub.is_late)

    sub.auto_penalty_score = penalty_score
    sub.final_score = final_score
    sub.assistant_note = payload.assistant_note
    sub.status = "reviewed"
    db.commit()
    return {
        "submission_id": sub.id,
        "status": sub.status,
        "auto_penalty_score": penalty_score,
        "final_score": final_score,
    }


@router.get("/submissions/{submission_id}/pages/{page_num}")
def get_page_image(submission_id: int, page_num: int):
    img = PAGE_CACHE_DIR / f"submission_{submission_id}" / f"page_{page_num:02d}.jpg"
    if not img.exists():
        raise HTTPException(status_code=404, detail="Halaman tidak ditemukan.")
    return FileResponse(img, media_type="image/jpeg")


@router.get("/assignments/{assignment_id}/export")
def export_gradebook(assignment_id: int, db: Session = Depends(get_db)):
    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.criteria))
        .filter(Assignment.id == assignment_id)
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=404, detail="Tugas tidak ditemukan.")

    submissions = (
        db.query(Submission)
        .options(selectinload(Submission.scores))
        .filter(Submission.assignment_id == assignment_id)
        .order_by(Submission.id.asc())
        .all()
    )
    xlsx_stream = build_gradebook_xlsx(assignment, submissions)
    filename = f"rekap_{assignment.title.replace(' ', '_')}.xlsx"
    return StreamingResponse(
        xlsx_stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/submissions/{submission_id}/code")
def get_submission_code(submission_id: int):
    cache_file = PAGE_CACHE_DIR / f"submission_{submission_id}" / "code_result.json"
    if not cache_file.exists():
        return {"has_code": False}
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["has_code"] = True
    return data


def _collect_course_sap_data(course_id: int, db: Session):
    """Kumpulkan semua assignment SAP (MODUL 1..4 JURNAL & TAKE HOME), submission, dan roster untuk 1 course."""
    sap_assignments = (
        db.query(Assignment)
        .options(selectinload(Assignment.criteria))
        .filter(Assignment.course_id == course_id)
        .all()
    )
    assignments_by_key = {
        (a.title or "").strip(): a
        for a in sap_assignments
        if (a.title or "").strip() in SAP_TEMPLATE_KEYS
    }
    if not assignments_by_key:
        raise HTTPException(status_code=404, detail="Belum ada modul SAP pada mata kuliah ini.")

    assignment_ids = [a.id for a in assignments_by_key.values()]
    id_to_key = {a.id: key for key, a in assignments_by_key.items()}

    all_subs = (
        db.query(Submission)
        .options(selectinload(Submission.scores))
        .filter(Submission.assignment_id.in_(assignment_ids))
        .order_by(Submission.id.asc())
        .all()
    )

    roster_rows = (
        db.query(StudentRoster)
        .filter(StudentRoster.course_id == course_id)
        .all()
    )
    roster_by_nim = {(r.nim or "").strip(): r for r in roster_rows if (r.nim or "").strip()}
    return assignments_by_key, id_to_key, all_subs, roster_by_nim


def _resolve_sap_user_for_student(roster_row, subs_by_key: dict) -> str:
    if roster_row is not None:
        ext = (
            getattr(roster_row, "external_id", None)
            or getattr(roster_row, "sap_user_id", None)
            or getattr(roster_row, "external_user_id", None)
        )
        if ext:
            return str(ext).strip()
    for sub in subs_by_key.values():
        raw = getattr(sub, "ai_raw_json", None)
        if not raw:
            continue
        try:
            ids = json.loads(raw).get("detected_identities") or []
            if ids:
                return str(ids[0]).strip()
        except Exception:
            continue
    return "-"


@router.get("/courses/{course_id}/sap/export-student/{nim}")
def export_sap_student_workbook(course_id: int, nim: str, db: Session = Depends(get_db)):
    clean_nim = (nim or "").strip()
    if not clean_nim:
        raise HTTPException(status_code=400, detail="NIM praktikan tidak valid.")

    assignments_by_key, id_to_key, all_subs, roster_by_nim = _collect_course_sap_data(course_id, db)

    subs_by_key: dict[str, Submission] = {}
    fallback_name = ""
    fallback_class = ""
    for sub in all_subs:
        if (sub.nim or "").strip() == clean_nim:
            key = id_to_key.get(sub.assignment_id)
            if key:
                subs_by_key[key] = sub  # id.asc -> selalu ambil submission terbaru per modul
            if sub.student_name:
                fallback_name = sub.student_name
            if sub.class_name:
                fallback_class = sub.class_name

    roster_row = roster_by_nim.get(clean_nim)
    if not subs_by_key and roster_row is None:
        raise HTTPException(status_code=404, detail=f"Tidak ditemukan data SAP untuk NIM '{clean_nim}'.")

    student_name = (
        (getattr(roster_row, "full_name", None) or getattr(roster_row, "name", None) or "")
        if roster_row
        else ""
    ) or fallback_name or "-"
    class_name = (getattr(roster_row, "class_name", None) if roster_row else "") or fallback_class or "-"
    sap_user = _resolve_sap_user_for_student(roster_row, subs_by_key)

    xlsx_stream = build_sap_student_workbook_xlsx(
        student_info={
            "nim": clean_nim,
            "nama": student_name,
            "kelas": class_name,
            "sap_user": sap_user,
        },
        assignments_by_key=assignments_by_key,
        submissions_by_key=subs_by_key,
    )
    safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in student_name.strip()).strip("_") or "praktikan"
    filename = f"rekap_SAP_{clean_nim}_{safe_name}.xlsx"
    return StreamingResponse(
        xlsx_stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/courses/{course_id}/sap/export-all-students")
def export_sap_all_students_zip(course_id: int, db: Session = Depends(get_db)):
    assignments_by_key, id_to_key, all_subs, roster_by_nim = _collect_course_sap_data(course_id, db)

    grouped: dict[str, dict] = {}
    for sub in all_subs:
        clean_nim = (sub.nim or "").strip()
        group_key = clean_nim or f"NO_NIM_{sub.id}"
        entry = grouped.setdefault(
            group_key,
            {
                "nim": clean_nim,
                "fallback_name": "",
                "fallback_class": "",
                "subs_by_key": {},
            },
        )
        key = id_to_key.get(sub.assignment_id)
        if key:
            entry["subs_by_key"][key] = sub
        if sub.student_name:
            entry["fallback_name"] = sub.student_name
        if sub.class_name:
            entry["fallback_class"] = sub.class_name

    if not grouped:
        raise HTTPException(status_code=404, detail="Belum ada submission SAP untuk diexport.")

    students_records = []
    for gkey in sorted(grouped.keys()):
        entry = grouped[gkey]
        clean_nim = entry["nim"]
        roster_row = roster_by_nim.get(clean_nim) if clean_nim else None
        student_name = (
            (getattr(roster_row, "full_name", None) or getattr(roster_row, "name", None) or "")
            if roster_row
            else ""
        ) or entry["fallback_name"] or "-"
        class_name = (getattr(roster_row, "class_name", None) if roster_row else "") or entry["fallback_class"] or "-"
        sap_user = _resolve_sap_user_for_student(roster_row, entry["subs_by_key"])
        students_records.append(
            {
                "student_info": {
                    "nim": clean_nim or "-",
                    "nama": student_name,
                    "kelas": class_name,
                    "sap_user": sap_user,
                },
                "submissions_by_key": entry["subs_by_key"],
            }
        )

    zip_stream = build_sap_all_students_zip(students_records, assignments_by_key)
    filename = f"rekap_SAP_per_praktikan_course_{course_id}.zip"
    return StreamingResponse(
        zip_stream,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_SAP_TH_RE = re.compile(r"(?:TAKE[\s_.-]*HOME|(?<![A-Z0-9])TH)[\s_.-]*([1-4])(?![0-9])", re.IGNORECASE)
_SAP_JR_RE = re.compile(r"JURNAL[\s_.-]*([1-4])(?![0-9])", re.IGNORECASE)
_SAP_MOD_RE = re.compile(r"MODUL[\s_.-]*([1-4])(?![0-9])", re.IGNORECASE)


def _detect_sap_template_key(filename: str, member_path: str = "") -> str | None:
    """Deteksi key template SAP ('MODUL 1 - JURNAL' .. 'MODUL 4 - TAKE HOME') dari nama file atau path folder."""
    for text in (filename or "", member_path or ""):
        if not text:
            continue
        m_th = _SAP_TH_RE.search(text)
        if m_th:
            key = f"MODUL {m_th.group(1)} - TAKE HOME"
            if key in SAP_TEMPLATE_KEYS:
                return key
        m_jr = _SAP_JR_RE.search(text)
        if m_jr:
            key = f"MODUL {m_jr.group(1)} - JURNAL"
            if key in SAP_TEMPLATE_KEYS:
                return key
        m_mod = _SAP_MOD_RE.search(text)
        if m_mod:
            low = text.lower()
            if "take" in low or re.search(r"(?<![a-z0-9])th(?![a-z0-9])", low):
                key = f"MODUL {m_mod.group(1)} - TAKE HOME"
                if key in SAP_TEMPLATE_KEYS:
                    return key
            if "jurnal" in low:
                key = f"MODUL {m_mod.group(1)} - JURNAL"
                if key in SAP_TEMPLATE_KEYS:
                    return key
    return None


def _get_or_create_sap_assignment(db: Session, course_id: int, template_key: str) -> tuple[Assignment, bool]:
    existing = (
        db.query(Assignment)
        .options(selectinload(Assignment.course), selectinload(Assignment.criteria))
        .filter(Assignment.course_id == course_id, Assignment.title == template_key)
        .first()
    )
    if existing:
        if not existing.criteria:
            for idx, item in enumerate(get_template(template_key)):
                db.add(
                    RubricCriterion(
                        assignment_id=existing.id,
                        order_index=idx,
                        name=item["label"],
                        max_score=float(item["nilai_maks"]),
                        weight=1.0,
                        ai_guideline=f"Target {item.get('jumlah_ss', 0)} screenshot (SAP {template_key})",
                    )
                )
            db.flush()
        return existing, False

    assignment = Assignment(
        course_id=course_id,
        title=template_key,
        instructions=f"Modul SAP otomatis ({template_key})",
        penalty_rules_json="[]",
    )
    db.add(assignment)
    db.flush()

    for idx, item in enumerate(get_template(template_key)):
        db.add(
            RubricCriterion(
                assignment_id=assignment.id,
                order_index=idx,
                name=item["label"],
                max_score=float(item["nilai_maks"]),
                weight=1.0,
                ai_guideline=f"Target {item.get('jumlah_ss', 0)} screenshot (SAP {template_key})",
            )
        )
    db.flush()
    db.refresh(assignment)
    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.course), selectinload(Assignment.criteria))
        .filter(Assignment.id == assignment.id)
        .first()
    )
    return assignment, True


@router.post("/courses/{course_id}/sap/upload-zip")
async def upload_sap_multi_module_zip(
    course_id: int,
    files: list[UploadFile] = File(...),
    is_late: bool = Form(False),
    db: Session = Depends(get_db),
):
    """Upload 1 atau banyak file ZIP/PDF per praktikan (Modul 1-4 Jurnal & Take Home).

    Otomatis mendeteksi modul tiap PDF, membuatkan Assignment + Rubrik SAP jika belum ada,
    mendaftarkan submission ke modul yang sesuai, dan melaporkan file yang dilewati.
    """
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=404, detail="Mata kuliah tidak ditemukan.")

    assignment_cache: dict[str, Assignment] = {}
    created_modules: set[str] = set()
    created_items: list[dict] = []
    skipped_items: list[dict] = []

    def _register_detected_pdf(pdf_name: str, pdf_bytes: bytes, member_path: str = ""):
        tpl_key = _detect_sap_template_key(pdf_name, member_path)
        if not tpl_key:
            skipped_items.append({
                "filename": pdf_name,
                "reason": "Nama file/folder tidak memuat pola JURNAL 1-4 atau TAKEHOME 1-4.",
            })
            return

        if tpl_key not in assignment_cache:
            asg, was_created = _get_or_create_sap_assignment(db, course_id, tpl_key)
            assignment_cache[tpl_key] = asg
            if was_created:
                created_modules.add(tpl_key)
        asg = assignment_cache[tpl_key]

        save_dir = UPLOADS_DIR / f"assignment_{asg.id}"
        save_dir.mkdir(parents=True, exist_ok=True)
        dest = save_dir / pdf_name
        dest.write_bytes(pdf_bytes)

        reg = _register_pdf_submission(db, asg, pdf_name, dest, is_late)
        created_items.append({
            "id": reg["id"],
            "assignment_id": asg.id,
            "template_key": tpl_key,
            "filename": pdf_name,
        })

    def _walk_zip(zf_obj: zipfile.ZipFile, depth: int = 0):
        if depth > 2:
            return
        for member in zf_obj.namelist():
            low = member.lower()
            name_only = Path(member).name
            if member.endswith("/") or "__macosx/" in low or not name_only or name_only.startswith("."):
                continue
            if low.endswith(".pdf"):
                _register_detected_pdf(name_only, zf_obj.read(member), member)
            elif low.endswith(".zip"):
                try:
                    with zipfile.ZipFile(io.BytesIO(zf_obj.read(member)), "r") as nested_zf:
                        _walk_zip(nested_zf, depth + 1)
                except zipfile.BadZipFile:
                    skipped_items.append({"filename": name_only, "reason": "File ZIP di dalam ZIP rusak."})
            else:
                skipped_items.append({"filename": name_only, "reason": "Bukan file .pdf."})

    for f in files:
        safe_name = Path(f.filename or "upload.zip").name
        raw_bytes = await f.read()
        low = safe_name.lower()
        if low.endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                    _walk_zip(zf, 0)
            except zipfile.BadZipFile:
                skipped_items.append({"filename": safe_name, "reason": "File ZIP rusak atau tidak valid."})
        elif low.endswith(".pdf"):
            _register_detected_pdf(safe_name, raw_bytes, safe_name)
        else:
            skipped_items.append({"filename": safe_name, "reason": "Hanya mendukung file .zip atau .pdf."})

    if not created_items and skipped_items:
        db.rollback()
        return {
            "uploaded": 0,
            "created_modules": [],
            "items": [],
            "skipped": skipped_items,
        }

    db.commit()
    created_items.sort(key=lambda x: (x["template_key"], x["filename"]))
    return {
        "uploaded": len(created_items),
        "created_modules": sorted(created_modules),
        "items": created_items,
        "skipped": skipped_items,
    }


@router.delete("/submissions/{submission_id}")
def delete_submission(submission_id: int, db: Session = Depends(get_db)):
    sub = db.query(Submission).filter(Submission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission tidak ditemukan.")

    stored_path = sub.stored_path
    db.delete(sub)
    db.commit()

    shutil.rmtree(PAGE_CACHE_DIR / f"submission_{submission_id}", ignore_errors=True)
    if stored_path:
        still_used = db.query(Submission).filter(Submission.stored_path == stored_path).first()
        if not still_used:
            try:
                Path(stored_path).unlink(missing_ok=True)
            except OSError:
                pass

    return {"deleted": True, "submission_id": submission_id}