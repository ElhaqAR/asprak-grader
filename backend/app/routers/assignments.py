import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload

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