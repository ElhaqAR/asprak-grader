import json
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload

from app.config import PAGE_CACHE_DIR, UPLOADS_DIR
from app.database import get_db
from app.models import Assignment, Submission, SubmissionScore
from app.services.excel_exporter import build_gradebook_xlsx
from app.services.file_validator import validate_submission_filename
from app.services.gemini_grader import grade_code_with_gemini, grade_with_gemini
from app.services.pdf_processor import process_pdf
from app.services.code_runner import extract_and_run_csharp

router = APIRouter(prefix="/api", tags=["Submissions"])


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
    assignment = db.query(Assignment).options(selectinload(Assignment.course)).filter(Assignment.id == assignment_id).first()
    if not assignment:
        raise HTTPException(status_code=404, detail="Tugas tidak ditemukan.")

    save_dir = UPLOADS_DIR / f"assignment_{assignment_id}"
    save_dir.mkdir(parents=True, exist_ok=True)

    created = []
    for f in files:
        safe_name = Path(f.filename or "submission.pdf").name
        dest = save_dir / safe_name
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out)

        val = validate_submission_filename(
            filename=safe_name,
            allowed_ext=assignment.course.allowed_ext,
            filename_regex=assignment.course.filename_regex,
            penalty_rules_json=assignment.penalty_rules_json,
            is_late=is_late,
        )

        sub = Submission(
            assignment_id=assignment_id,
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
        created.append({"id": sub.id, "filename": safe_name, "validation": val})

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


class ReviewPayload(BaseModel):
    scores: list[ScoreOverride]
    assistant_note: str | None = None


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

    for item in payload.scores:
        if item.criterion_id in score_map:
            row = score_map[item.criterion_id]
            row.final_score = item.final_score
            row.override_note = item.override_note

    raw_total = sum((s.final_score or 0.0) * weight_map.get(s.criterion_id, 1.0) for s in sub.scores)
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