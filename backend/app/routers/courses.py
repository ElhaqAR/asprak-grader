from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Course

router = APIRouter(prefix="/api/courses", tags=["Courses"])


class CourseCreate(BaseModel):
    name: str
    code: str
    task_type: str = "pdf_screenshot"  # pdf_screenshot / sql / code
    allowed_ext: str = ".pdf"
    filename_regex: str | None = None


@router.get("")
def list_courses(db: Session = Depends(get_db)):
    return db.query(Course).order_by(Course.id.desc()).all()


@router.post("")
def create_course(payload: CourseCreate, db: Session = Depends(get_db)):
    existing = db.query(Course).filter(Course.code == payload.code).first()
    if existing:
        raise HTTPException(status_code=400, detail="Kode mata kuliah sudah ada.")
    course = Course(**payload.model_dump())
    db.add(course)
    db.commit()
    db.refresh(course)
    return course


@router.delete("/{course_id}")
def delete_course(course_id: int, db: Session = Depends(get_db)):
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Mata kuliah tidak ditemukan.")
    db.delete(course)
    db.commit()
    return {"deleted": True}