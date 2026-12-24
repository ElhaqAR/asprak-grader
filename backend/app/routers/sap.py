import csv
import io
import json
import re
import uuid
from pathlib import Path

import fitz  # PyMuPDF
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import PAGE_CACHE_DIR
from app.database import get_db
from app.models import Assignment, Course, RubricCriterion, StudentRoster, Submission, SubmissionScore
from app.services.sap_calculator import (
    calculate_sap_score,
    check_sap_user_match,
    get_template,
    list_template_summaries,
)
from app.services.sap_pdf_analyzer import analyze_sap_pdf

router = APIRouter(prefix="/api", tags=["SAP & Roster"])

UPLOAD_ROOT = Path("data/uploads/sap")


class SapRowEntry(BaseModel):
    index: int
    A: int = 0
    B: int = 0
    C: int = 0
    D: int = 0
    E: int = 0
    F: int = 0


class SapCalculateRequest(BaseModel):
    template_key: str
    rows: list[SapRowEntry] = Field(default_factory=list)
    feedback_score: float = 0.0
    penalty_points: float = 0.0


def _pick(row: dict, candidates: list[str]) -> str:
    lowered = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k is not None}
    for cand in candidates:
        if cand in lowered and lowered[cand]:
            return lowered[cand]
    return ""


def _get_student_name(student: StudentRoster) -> str:
    return getattr(student, "full_name", None) or getattr(student, "name", None) or ""


def _get_student_sap_id(student: StudentRoster) -> str | None:
    return (
        getattr(student, "external_id", None)
        or getattr(student, "sap_user_id", None)
        or getattr(student, "external_user_id", None)
    )


def _safe_filename(name: str) -> str:
    base = Path(name or "submission.pdf").name
    return re.sub(r"[^\w.\- ]+", "_", base)


def _render_submission_pages(pdf_bytes: bytes, submission_id: int, dpi: int = 120) -> int:
    """Render semua halaman PDF ke PAGE_CACHE_DIR/submission_{id}/page_XX.jpg agar PDF Viewer utama bisa membukanya."""
    out_dir = PAGE_CACHE_DIR / f"submission_{submission_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    total = len(doc)
    for idx in range(total):
        page = doc.load_page(idx)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
        img_path = out_dir / f"page_{idx + 1:02d}.jpg"
        pix.save(str(img_path))
    doc.close()
    return total


@router.get("/sap/templates")
def get_sap_templates():
    return list_template_summaries()


@router.get("/sap/templates/{template_key}")
def get_sap_template_detail(template_key: str):
    try:
        return {"key": template_key, "items": get_template(template_key)}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/sap/calculate")
def post_sap_calculate(payload: SapCalculateRequest):
    try:
        return calculate_sap_score(
            template_key=payload.template_key,
            row_entries=[r.model_dump() for r in payload.rows],
            feedback_score=payload.feedback_score,
            penalty_points=payload.penalty_points,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/sap/analyze-pdf")
async def post_sap_analyze_pdf(
    file: UploadFile = File(...),
    template_key: str = Form(...),
    course_id: int | None = Form(None),
    nim_override: str = Form(""),
    assume_explanation_ok: bool = Form(False),
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Format file harus .pdf")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="File PDF kosong.")

    try:
        result = analyze_sap_pdf(
            pdf_bytes=pdf_bytes,
            filename=file.filename,
            template_key=template_key,
            assume_explanation_ok=assume_explanation_ok,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gagal menganalisis PDF: {e}")

    nim_to_check = (nim_override or result.get("detected_nim") or "").strip()
    detected_sap = (result.get("primary_sap_user_id") or "").strip()
    roster_check = None

    if course_id and nim_to_check:
        student = (
            db.query(StudentRoster)
            .filter(StudentRoster.course_id == course_id, StudentRoster.nim == nim_to_check)
            .first()
        )
        if not student:
            roster_check = check_sap_user_match(None, detected_sap)
            roster_check["nim"] = nim_to_check
        else:
            expected = _get_student_sap_id(student)
            roster_check = check_sap_user_match(expected, detected_sap)
            roster_check["nim"] = student.nim
            roster_check["name"] = _get_student_name(student)
            roster_check["class_name"] = student.class_name
            roster_check["expected_sap_user_id"] = expected

    result["roster_check"] = roster_check
    return result


@router.post("/sap/save-submission")
async def post_sap_save_submission(
    file: UploadFile = File(...),
    course_id: int = Form(...),
    template_key: str = Form(...),
    rows_json: str = Form("[]"),
    row_notes_json: str = Form("{}"),
    feedback_score: float = Form(0.0),
    penalty_points: float = Form(0.0),
    penalty_note: str = Form(""),
    nim: str = Form(""),
    student_name: str = Form(""),
    class_name: str = Form(""),
    primary_sap_user_id: str = Form(""),
    non_fullscreen_pages_json: str = Form("[]"),
    summary: str = Form(""),
    db: Session = Depends(get_db),
):
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=404, detail="Mata kuliah tidak ditemukan.")

    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Format file harus .pdf")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="File PDF kosong.")

    try:
        items = get_template(template_key)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))

    row_entries = json.loads(rows_json or "[]")
    row_notes = json.loads(row_notes_json or "{}")
    non_full_pages = json.loads(non_fullscreen_pages_json or "[]")

    calc = calculate_sap_score(
        template_key=template_key,
        row_entries=row_entries,
        feedback_score=feedback_score,
        penalty_points=penalty_points,
    )

    # 1. Cari atau buat otomatis Assignment (Modul / Tugas) sesuai nama template_key
    assignment = (
        db.query(Assignment)
        .filter(Assignment.course_id == course_id, Assignment.title == template_key)
        .first()
    )
    if not assignment:
        assignment = Assignment(
            course_id=course_id,
            title=template_key,
            instructions=f"Template penilaian otomatis SAP ({template_key}).",
            max_total_score=100.0,
        )
        db.add(assignment)
        db.flush()

        for idx, item in enumerate(items):
            db.add(
                RubricCriterion(
                    assignment_id=assignment.id,
                    name=item["label"],
                    max_score=float(item["nilai_maks"]),
                    weight=1.0,
                    ai_guideline=f"SS target: {item['jumlah_ss']}" if not item.get("is_feedback") else "Feedback 0-5",
                    order_index=idx + 1,
                )
            )
        db.flush()

    criteria = (
        db.query(RubricCriterion)
        .filter(RubricCriterion.assignment_id == assignment.id)
        .order_by(RubricCriterion.order_index)
        .all()
    )

    # 2. Simpan file PDF mentah ke disk
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    saved_name = f"{uuid.uuid4().hex[:8]}_{_safe_filename(file.filename)}"
    saved_path = UPLOAD_ROOT / saved_name
    saved_path.write_bytes(pdf_bytes)

    # 3. Simpan Submission ke database
    ai_raw = {
        "fullscreen_all_ok": len(non_full_pages) == 0,
        "fullscreen_issue_pages": non_full_pages,
        "detected_identities": [x for x in [primary_sap_user_id.strip()] if x],
        "overall_summary": summary or f"Disimpan dari SAP Generator ({template_key}).",
    }

    sub = Submission(
        assignment_id=assignment.id,
        nim=nim.strip() or None,
        student_name=student_name.strip() or Path(file.filename).stem,
        class_name=class_name.strip() or None,
        original_filename=file.filename,
        stored_path=str(saved_path.resolve()),
        is_late=False,
        auto_penalty_score=float(penalty_points or 0.0),
        auto_penalty_note=penalty_note.strip() or None,
        ai_raw_json=json.dumps(ai_raw, ensure_ascii=False),
        status="reviewed",
        final_score=float(calc["final_score"]),
        assistant_note=f"SAP Generator · Skor awal {calc['raw_total']:.2f} - penalti {penalty_points:.0f}",
    )
    db.add(sub)
    db.flush()

    # 4. Render seluruh halaman PDF ke PAGE_CACHE_DIR agar GET /api/submissions/{id}/pages/{page_num} langsung tampil
    page_count = _render_submission_pages(pdf_bytes, sub.id)

    breakdown_by_idx = {b["index"]: b for b in calc.get("breakdown", [])}
    counts_by_idx = {int(r.get("index", -1)): r for r in row_entries}

    for idx, crit in enumerate(criteria):
        b = breakdown_by_idx.get(idx)
        score_val = float(b["score"]) if b else 0.0
        item_counts = counts_by_idx.get(idx, {})
        if items[idx].get("is_feedback"):
            reason = f"Feedback: {feedback_score:g} / {items[idx]['nilai_maks']:g}"
        else:
            parts = [
                f"{k}:{int(item_counts.get(k, 0))}"
                for k in ("A", "B", "C", "D", "E", "F")
                if int(item_counts.get(k, 0)) > 0
            ]
            note = row_notes.get(str(idx)) or row_notes.get(idx) or ""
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

    db.commit()
    return {
        "status": "ok",
        "assignment_id": assignment.id,
        "assignment_title": assignment.title,
        "submission_id": sub.id,
        "original_filename": sub.original_filename,
        "final_score": sub.final_score,
        "page_count": page_count,
    }


@router.get("/courses/{course_id}/roster")
def list_course_roster(course_id: int, db: Session = Depends(get_db)):
    rows = db.query(StudentRoster).filter(StudentRoster.course_id == course_id).all()
    return [
        {
            "id": r.id,
            "nim": r.nim,
            "name": _get_student_name(r),
            "full_name": _get_student_name(r),
            "class_name": r.class_name,
            "sap_user_id": _get_student_sap_id(r),
        }
        for r in rows
    ]


@router.post("/courses/{course_id}/roster/upload")
async def upload_course_roster_csv(
    course_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=404, detail="Mata kuliah tidak ditemukan.")

    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Format file harus .csv")

    raw_bytes = await file.read()
    text = raw_bytes.decode("utf-8-sig", errors="replace")

    sample = text[:2048]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)

    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="Header CSV kosong atau tidak terbaca.")

    name_attr = "full_name" if hasattr(StudentRoster, "full_name") else "name"
    if hasattr(StudentRoster, "external_id"):
        sap_attr = "external_id"
    elif hasattr(StudentRoster, "sap_user_id"):
        sap_attr = "sap_user_id"
    else:
        sap_attr = "external_user_id"

    inserted = 0
    updated = 0
    skipped = 0

    for row in reader:
        nim = _pick(row, ["nim", "student_id", "npm"])
        if not nim:
            skipped += 1
            continue
        name = _pick(row, ["nama", "name", "full_name", "nama lengkap", "mahasiswa"])
        class_name = _pick(row, ["kelas", "class", "class_name", "batch/class"])
        sap_id = _pick(
            row,
            [
                "user id sap",
                "userid sap",
                "sap_user_id",
                "external_id",
                "username",
                "user_id",
                "user id",
                "sap",
                "id sap",
            ],
        )

        existing = (
            db.query(StudentRoster)
            .filter(StudentRoster.course_id == course_id, StudentRoster.nim == nim)
            .first()
        )
        if existing:
            if name:
                setattr(existing, name_attr, name)
            if class_name:
                existing.class_name = class_name
            if sap_id:
                setattr(existing, sap_attr, sap_id)
            updated += 1
        else:
            kwargs = {
                "course_id": course_id,
                "nim": nim,
                "class_name": class_name or None,
            }
            kwargs[name_attr] = name or nim
            kwargs[sap_attr] = sap_id or None
            db.add(StudentRoster(**kwargs))
            inserted += 1

    db.commit()
    return {
        "status": "ok",
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "delimiter_used": delimiter,
    }


@router.get("/courses/{course_id}/roster/check")
def check_roster_sap_user(
    course_id: int,
    nim: str = Query(...),
    sap_user_id: str = Query(""),
    db: Session = Depends(get_db),
):
    student = (
        db.query(StudentRoster)
        .filter(StudentRoster.course_id == course_id, StudentRoster.nim == nim.strip())
        .first()
    )
    if not student:
        return check_sap_user_match(None, sap_user_id)

    expected = _get_student_sap_id(student)
    result = check_sap_user_match(expected, sap_user_id)
    result["nim"] = student.nim
    result["name"] = _get_student_name(student)
    result["class_name"] = student.class_name
    result["expected_sap_user_id"] = expected
    return result