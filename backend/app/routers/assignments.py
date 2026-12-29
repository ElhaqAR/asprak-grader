import json
import shutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload

from app.config import PAGE_CACHE_DIR, UPLOADS_DIR
from app.database import get_db
from app.models import Assignment, Course, RubricCriterion

router = APIRouter(prefix="/api/assignments", tags=["Assignments"])


class CriterionInput(BaseModel):
    name: str
    max_score: float = 100.0
    weight: float = 1.0
    ai_guideline: str | None = None
    order_index: int = 0


class PenaltyRule(BaseModel):
    rule: str  # wrong_filename / wrong_extension / late / not_fullscreen
    type: str  # points / percent
    value: float


class AssignmentCreate(BaseModel):
    course_id: int
    title: str
    instructions: str | None = None
    answer_key: str | None = None
    penalty_rules: list[PenaltyRule] = []
    max_total_score: float = 100.0
    criteria: list[CriterionInput] = []


@router.get("")
def list_assignments(course_id: int | None = None, db: Session = Depends(get_db)):
    q = db.query(Assignment).options(selectinload(Assignment.criteria))
    if course_id:
        q = q.filter(Assignment.course_id == course_id)
    return q.order_by(Assignment.id.desc()).all()


@router.post("")
def create_assignment(payload: AssignmentCreate, db: Session = Depends(get_db)):
    if not db.get(Course, payload.course_id):
        raise HTTPException(status_code=404, detail="Mata kuliah tidak ditemukan.")

    assignment = Assignment(
        course_id=payload.course_id,
        title=payload.title,
        instructions=payload.instructions,
        answer_key=payload.answer_key,
        penalty_rules_json=json.dumps([r.model_dump() for r in payload.penalty_rules]),
        max_total_score=payload.max_total_score,
    )
    db.add(assignment)
    db.flush()

    for idx, c in enumerate(payload.criteria):
        db.add(
            RubricCriterion(
                assignment_id=assignment.id,
                name=c.name,
                max_score=c.max_score,
                weight=c.weight,
                ai_guideline=c.ai_guideline,
                order_index=c.order_index or idx,
            )
        )

    db.commit()
    return (
        db.query(Assignment)
        .options(selectinload(Assignment.criteria))
        .filter(Assignment.id == assignment.id)
        .first()
    )

class CriterionUpdateInput(BaseModel):
    id: int | None = None
    name: str
    max_score: float = 100.0
    weight: float = 1.0
    ai_guideline: str | None = None
    order_index: int = 0


class AssignmentUpdate(BaseModel):
    title: str
    instructions: str | None = None
    answer_key: str | None = None
    criteria: list[CriterionUpdateInput] = []


@router.put("/{assignment_id}")
def update_assignment(assignment_id: int, payload: AssignmentUpdate, db: Session = Depends(get_db)):
    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.criteria))
        .filter(Assignment.id == assignment_id)
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=404, detail="Modul tidak ditemukan.")

    assignment.title = payload.title
    assignment.instructions = payload.instructions
    assignment.answer_key = payload.answer_key

    existing_map = {c.id: c for c in assignment.criteria}
    keep_ids = set()

    for idx, item in enumerate(payload.criteria):
        if item.id and item.id in existing_map:
            c = existing_map[item.id]
            c.name = item.name
            c.max_score = item.max_score
            c.weight = item.weight
            c.ai_guideline = item.ai_guideline
            c.order_index = item.order_index or idx + 1
            keep_ids.add(c.id)
        else:
            new_c = RubricCriterion(
                assignment_id=assignment.id,
                name=item.name,
                max_score=item.max_score,
                weight=item.weight,
                ai_guideline=item.ai_guideline,
                order_index=item.order_index or idx + 1,
            )
            db.add(new_c)

    for old_id, old_c in existing_map.items():
        if old_id not in keep_ids:
            db.delete(old_c)

    db.commit()
    return (
        db.query(Assignment)
        .options(selectinload(Assignment.criteria))
        .filter(Assignment.id == assignment.id)
        .first()
    )


@router.delete("/{assignment_id}")
def delete_assignment(assignment_id: int, db: Session = Depends(get_db)):
    assignment = (
        db.query(Assignment)
        .options(selectinload(Assignment.submissions))
        .filter(Assignment.id == assignment_id)
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=404, detail="Modul / tugas tidak ditemukan.")

    sub_ids = [s.id for s in (assignment.submissions or [])]
    db.delete(assignment)
    db.commit()

    # Bersihkan cache halaman dan folder upload modul di disk secara aman
    for sid in sub_ids:
        shutil.rmtree(PAGE_CACHE_DIR / f"submission_{sid}", ignore_errors=True)
    shutil.rmtree(UPLOADS_DIR / f"assignment_{assignment_id}", ignore_errors=True)

    return {"deleted": True, "assignment_id": assignment_id}