from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_student
from app.database import get_db
from app.models import Attempt, Ecue, Exam, Lesson, Question, User, utcnow
from app.schemas import AnswersIn
from app.services import quiz

router = APIRouter(tags=["Étudiant"])


async def visible_ecue(db: AsyncSession, user: User, ecue_id: int) -> Ecue:
    ecue = await db.get(Ecue, ecue_id)
    if not ecue or not ecue.is_active or ecue.establishment_id != user.establishment_id:
        raise HTTPException(404, "ECUE introuvable.")
    return ecue


async def question_counts(db: AsyncSession, lesson_ids: list[int]) -> dict[int, int]:
    rows = await db.execute(
        select(Question.lesson_id, func.count(Question.id))
        .where(Question.lesson_id.in_(lesson_ids), Question.is_active)
        .group_by(Question.lesson_id)
    )
    return dict(rows.all())


@router.get("/ecues")
async def ecues(user: User = Depends(require_student), db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Ecue).where(Ecue.establishment_id == user.establishment_id, Ecue.is_active)
                      .order_by(Ecue.code))
    return [{"id": e.id, "code": e.code, "title": e.title, "description": e.description, "level": e.level,
             "semester": e.semester, "lesson_count": sum(lesson.is_active for lesson in e.lessons)}
            for e in rows]


@router.get("/ecues/{ecue_id}")
async def ecue_detail(ecue_id: int, user: User = Depends(require_student), db: AsyncSession = Depends(get_db)):
    ecue = await visible_ecue(db, user, ecue_id)
    active = [lesson for lesson in ecue.lessons if lesson.is_active]
    counts = await question_counts(db, [lesson.id for lesson in active])
    exams = await db.scalars(select(Exam).where(Exam.ecue_id == ecue.id, Exam.is_published).order_by(Exam.title))

    async def usage(**target) -> dict:
        return {"attempts_used": await quiz.attempts_used(db, user.id, **target),
                "in_progress": bool(await quiz.attempts_used(db, user.id, status="in_progress", **target))}

    return {
        "id": ecue.id, "code": ecue.code, "title": ecue.title, "description": ecue.description,
        "lessons": [{
            "id": x.id, "title": x.title, "position": x.position,
            "question_count": min(counts.get(x.id, 0), x.question_count or counts.get(x.id, 0)),
            "duration_minutes": x.duration_minutes, "max_attempts": x.max_attempts,
            "opens_at": x.opens_at, "closes_at": x.closes_at, "window": quiz.window_state(x),
            **await usage(lesson_id=x.id),
        } for x in active],
        "exams": [{
            "id": x.id, "title": x.title, "description": x.description,
            "question_count": sum(p.question_count for p in x.parts),
            "duration_minutes": x.duration_minutes, "max_attempts": x.max_attempts,
            "opens_at": x.opens_at, "closes_at": x.closes_at, "window": quiz.window_state(x),
            **await usage(exam_id=x.id),
        } for x in exams],
    }


@router.post("/lessons/{lesson_id}/attempts")
async def start_training(lesson_id: int, user: User = Depends(require_student), db: AsyncSession = Depends(get_db)):
    lesson = await db.get(Lesson, lesson_id)
    if not lesson or not lesson.is_active:
        raise HTTPException(404, "Leçon introuvable.")
    await visible_ecue(db, user, lesson.ecue_id)
    return quiz.detail(await quiz.start_training(db, user, lesson))


@router.post("/exams/{exam_id}/attempts")
async def start_exam(exam_id: int, user: User = Depends(require_student), db: AsyncSession = Depends(get_db)):
    exam = await db.get(Exam, exam_id)
    if not exam or not exam.is_published:
        raise HTTPException(404, "Examen introuvable.")
    await visible_ecue(db, user, exam.ecue_id)
    return quiz.detail(await quiz.start_exam(db, user, exam))


async def own_attempt(db: AsyncSession, user: User, attempt_id: int, lock: bool = False) -> Attempt:
    query = select(Attempt).where(Attempt.id == attempt_id, Attempt.user_id == user.id)
    if lock:
        query = query.with_for_update()
    attempt = await db.scalar(query)
    if not attempt:
        raise HTTPException(404, "Tentative introuvable.")
    return attempt


@router.get("/attempts")
async def my_attempts(user: User = Depends(require_student), db: AsyncSession = Depends(get_db)):
    await quiz.close_all_expired(db)
    rows = await db.scalars(select(Attempt).where(Attempt.user_id == user.id).order_by(Attempt.started_at.desc()))
    return [quiz.summary(a) for a in rows]


@router.get("/attempts/{attempt_id}")
async def get_attempt(attempt_id: int, user: User = Depends(require_student), db: AsyncSession = Depends(get_db)):
    attempt = await own_attempt(db, user, attempt_id, lock=True)
    if quiz.close_if_expired(attempt):
        await db.commit()
    return quiz.detail(attempt)


async def running_attempt(db: AsyncSession, user: User, attempt_id: int) -> Attempt:
    attempt = await own_attempt(db, user, attempt_id, lock=True)
    if quiz.close_if_expired(attempt):
        await db.commit()
    if attempt.status != "in_progress":
        raise HTTPException(409, "Cette tentative est terminée.")
    return attempt


@router.post("/attempts/{attempt_id}/questions/{item_id}/open")
async def open_question(attempt_id: int, item_id: int, user: User = Depends(require_student),
                        db: AsyncSession = Depends(get_db)):
    """Lance le chrono d'une question. Le rouvrir ne le remet jamais à zéro."""
    attempt = await running_attempt(db, user, attempt_id)
    item = next((i for i in attempt.items if i.id == item_id), None)
    if not item:
        raise HTTPException(404, "Question introuvable.")
    item.opened_at = item.opened_at or utcnow()
    await db.commit()
    return quiz.item_view(item, done=False)


@router.put("/attempts/{attempt_id}/answers")
async def autosave(attempt_id: int, data: AnswersIn, user: User = Depends(require_student),
                   db: AsyncSession = Depends(get_db)):
    attempt = await running_attempt(db, user, attempt_id)
    quiz.save_answers(attempt, data.answers)
    await db.commit()
    return {"saved": True}


@router.post("/attempts/{attempt_id}/submit")
async def submit(attempt_id: int, data: AnswersIn, user: User = Depends(require_student),
                 db: AsyncSession = Depends(get_db)):
    attempt = await own_attempt(db, user, attempt_id, lock=True)
    if attempt.status != "in_progress":
        raise HTTPException(409, "Cette tentative est déjà terminée.")
    # Hors délai : les réponses envoyées sont ignorées, seules celles déjà enregistrées comptent.
    if not quiz.close_if_expired(attempt):
        quiz.save_answers(attempt, data.answers)
        quiz.grade(attempt)
    await db.commit()
    return quiz.detail(attempt)
