import csv
import io
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Course, StudentRoster
from app.services.sap_calculator import (
    calculate_sap_score,
    check_sap_user_match,
    get_template,
    list_template_summaries,
)
from app.services.sap_pdf_analyzer import analyze_sap_pdf

router = APIRouter(prefix="/api", tags=["SAP & Roster"])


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