from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import require_student
from app.database import get_db
from app.models import Attempt, Ecue, Exam, Lesson, Question, User
from app.schemas import AnswersIn
from app.services import quiz

router = APIRouter(tags=["Étudiant"])


def visible_ecue(db: Session, user: User, ecue_id: int) -> Ecue:
    ecue = db.get(Ecue, ecue_id)
    if not ecue or not ecue.is_active or ecue.establishment_id != user.establishment_id:
        raise HTTPException(404, "ECUE introuvable.")
    return ecue


def question_counts(db: Session, lesson_ids: list[int]) -> dict[int, int]:
    rows = db.execute(
        select(Question.lesson_id, func.count(Question.id))
        .where(Question.lesson_id.in_(lesson_ids), Question.is_active)
        .group_by(Question.lesson_id)
    )
    return dict(rows.all())


@router.get("/ecues")
def ecues(user: User = Depends(require_student), db: Session = Depends(get_db)):
    rows = db.scalars(select(Ecue).where(Ecue.establishment_id == user.establishment_id, Ecue.is_active)
                      .order_by(Ecue.code))
    return [{"id": e.id, "code": e.code, "title": e.title, "description": e.description, "level": e.level,
             "semester": e.semester, "lesson_count": sum(lesson.is_active for lesson in e.lessons)}
            for e in rows]


@router.get("/ecues/{ecue_id}")
def ecue_detail(ecue_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    ecue = visible_ecue(db, user, ecue_id)
    lessons = [lesson for lesson in ecue.lessons if lesson.is_active]
    counts = question_counts(db, [lesson.id for lesson in lessons])
    exams = db.scalars(select(Exam).where(Exam.ecue_id == ecue.id, Exam.is_published).order_by(Exam.title))
    return {
        "id": ecue.id, "code": ecue.code, "title": ecue.title, "description": ecue.description,
        "lessons": [{
            "id": x.id, "title": x.title, "position": x.position,
            "question_count": min(counts.get(x.id, 0), x.question_count or counts.get(x.id, 0)),
            "max_attempts": x.max_attempts,
            "attempts_used": quiz.attempts_used(db, user.id, lesson_id=x.id),
            "in_progress": bool(quiz.attempts_used(db, user.id, lesson_id=x.id, status="in_progress")),
        } for x in lessons],
        "exams": [{
            "id": x.id, "title": x.title, "description": x.description,
            "question_count": sum(p.question_count for p in x.parts),
            "duration_minutes": x.duration_minutes, "max_attempts": x.max_attempts,
            "attempts_used": quiz.attempts_used(db, user.id, exam_id=x.id),
            "in_progress": bool(quiz.attempts_used(db, user.id, exam_id=x.id, status="in_progress")),
        } for x in exams],
    }


@router.post("/lessons/{lesson_id}/attempts")
def start_training(lesson_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    lesson = db.get(Lesson, lesson_id)
    if not lesson or not lesson.is_active:
        raise HTTPException(404, "Leçon introuvable.")
    visible_ecue(db, user, lesson.ecue_id)
    return quiz.detail(quiz.start_training(db, user, lesson))


@router.post("/exams/{exam_id}/attempts")
def start_exam(exam_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam = db.get(Exam, exam_id)
    if not exam or not exam.is_published:
        raise HTTPException(404, "Examen introuvable.")
    visible_ecue(db, user, exam.ecue_id)
    return quiz.detail(quiz.start_exam(db, user, exam))


def own_attempt(db: Session, user: User, attempt_id: int, lock: bool = False) -> Attempt:
    query = select(Attempt).where(Attempt.id == attempt_id, Attempt.user_id == user.id)
    if lock:
        query = query.with_for_update()
    attempt = db.scalar(query)
    if not attempt:
        raise HTTPException(404, "Tentative introuvable.")
    return attempt


@router.get("/attempts")
def my_attempts(user: User = Depends(require_student), db: Session = Depends(get_db)):
    quiz.close_all_expired(db)
    rows = db.scalars(select(Attempt).where(Attempt.user_id == user.id).order_by(Attempt.started_at.desc()))
    return [quiz.summary(a) for a in rows]


@router.get("/attempts/{attempt_id}")
def get_attempt(attempt_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    attempt = own_attempt(db, user, attempt_id, lock=True)
    if quiz.close_if_expired(db, attempt):
        db.commit()
    return quiz.detail(attempt)


@router.put("/attempts/{attempt_id}/answers")
def autosave(attempt_id: int, data: AnswersIn, user: User = Depends(require_student),
             db: Session = Depends(get_db)):
    attempt = own_attempt(db, user, attempt_id, lock=True)
    if quiz.close_if_expired(db, attempt):
        db.commit()
    if attempt.status != "in_progress":
        raise HTTPException(409, "Cette tentative est terminée.")
    quiz.save_answers(attempt, data.answers)
    db.commit()
    return {"saved": True}


@router.post("/attempts/{attempt_id}/submit")
def submit(attempt_id: int, data: AnswersIn, user: User = Depends(require_student),
           db: Session = Depends(get_db)):
    attempt = own_attempt(db, user, attempt_id, lock=True)
    if attempt.status != "in_progress":
        raise HTTPException(409, "Cette tentative est déjà terminée.")
    # Hors délai : les réponses envoyées sont ignorées, seules celles déjà enregistrées comptent.
    if not quiz.close_if_expired(db, attempt):
        quiz.save_answers(attempt, data.answers)
        quiz.grade(attempt)
    db.commit()
    return quiz.detail(attempt)
