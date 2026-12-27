import json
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
from app.models import Assignment, StudentRoster, Submission, SubmissionScore
from app.services.code_runner import extract_and_run_csharp
from app.services.excel_exporter import build_gradebook_xlsx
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