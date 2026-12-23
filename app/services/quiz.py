import random
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Attempt, AttemptQuestion, Exam, Lesson, Question, User, utcnow
from app.services.questions import is_correct

_random = random.SystemRandom()


async def active_questions(db: AsyncSession, lesson_id: int) -> list[Question]:
    return list(await db.scalars(
        select(Question).where(Question.lesson_id == lesson_id, Question.is_active).order_by(Question.id)
    ))


def _snapshot(question: Question, shuffle_options: bool) -> dict:
    options = list(question.options)
    if shuffle_options:
        _random.shuffle(options)
    return {
        "type": question.type,
        "statement": question.statement,
        "options": options,
        "correct_answers": question.correct_answers,
        "explanation": question.explanation,
        "points": float(question.points),
        "time_limit_seconds": question.time_limit_seconds,
    }


def _draw(pool: list[Question], count: int | None, shuffle: bool) -> list[Question]:
    count = len(pool) if count is None else min(count, len(pool))
    if shuffle:
        return _random.sample(pool, count)
    return pool[:count]


async def attempts_used(db: AsyncSession, user_id: int, **target) -> int:
    return await db.scalar(select(func.count(Attempt.id)).filter_by(user_id=user_id, **target))


async def _resume_or_check(db: AsyncSession, user: User, limit: int | None, **target) -> Attempt | None:
    # Verrou sur l'étudiant : deux démarrages simultanés ne contournent pas la limite.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    current = await db.scalar(select(Attempt).filter_by(user_id=user.id, status="in_progress", **target))
    if current:
        if not close_if_expired(current):
            return current
        await db.commit()
        await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    if limit is not None and await attempts_used(db, user.id, **target) >= limit:
        raise HTTPException(409, "Nombre de tentatives autorisées atteint.")
    return None


async def _save(db: AsyncSession, attempt: Attempt, picked: list[Question], shuffle_options: bool,
                target: Lesson | Exam) -> Attempt:
    attempt.items = [
        AttemptQuestion(question_id=q.id, position=i, snapshot=_snapshot(q, shuffle_options))
        for i, q in enumerate(picked, start=1)
    ]
    attempt.started_at = utcnow()
    ends = [target.closes_at] if target.closes_at else []
    if target.duration_minutes:
        ends.append(attempt.started_at + timedelta(minutes=target.duration_minutes))
    attempt.deadline_at = min(ends, default=None)  # la fermeture coupe aussi les tests en cours
    db.add(attempt)
    await db.commit()
    # Recharge la tentative avec toutes ses relations.
    return await db.get(Attempt, attempt.id, populate_existing=True)


async def start_training(db: AsyncSession, user: User, lesson: Lesson) -> Attempt:
    current = await _resume_or_check(db, user, lesson.max_attempts, lesson_id=lesson.id)
    if current:
        return current
    check_window(lesson)
    pool = await active_questions(db, lesson.id)
    if not pool:
        raise HTTPException(409, "Cette leçon ne contient pas encore de question.")
    picked = _draw(pool, lesson.question_count, lesson.shuffle_questions)
    attempt = Attempt(user_id=user.id, mode="training", lesson_id=lesson.id,
                      show_correction=True, show_explanations=lesson.show_explanations)
    return await _save(db, attempt, picked, lesson.shuffle_options, lesson)


async def start_exam(db: AsyncSession, user: User, exam: Exam) -> Attempt:
    current = await _resume_or_check(db, user, exam.max_attempts, exam_id=exam.id)
    if current:
        return current
    check_window(exam)
    picked: list[Question] = []
    for part in sorted(exam.parts, key=lambda p: (p.lesson.position, p.lesson_id)):
        pool = await active_questions(db, part.lesson_id)
        if len(pool) < part.question_count:
            raise HTTPException(409, "Cet examen est momentanément indisponible (questions insuffisantes).")
        picked += _draw(pool, part.question_count, exam.shuffle_questions)
    if exam.shuffle_questions:
        _random.shuffle(picked)
    attempt = Attempt(user_id=user.id, mode="exam", exam_id=exam.id,
                      show_correction=exam.show_correction, show_explanations=exam.show_correction)
    return await _save(db, attempt, picked, exam.shuffle_options, exam)


def time_limit(item: AttemptQuestion) -> int | None:
    return item.snapshot.get("time_limit_seconds")


def remaining_seconds(item: AttemptQuestion) -> int | None:
    if not time_limit(item) or not item.opened_at:
        return None
    end = item.opened_at + timedelta(seconds=time_limit(item))
    return max(0, round((end - utcnow()).total_seconds()))


def accepts_answer(item: AttemptQuestion) -> bool:
    """Une question chronométrée n'accepte de réponse qu'entre son ouverture et son échéance."""
    if not time_limit(item):
        return True
    if not item.opened_at:
        return False
    delay = time_limit(item) + get_settings().answer_grace_seconds
    return utcnow() <= item.opened_at + timedelta(seconds=delay)


def save_answers(attempt: Attempt, answers) -> None:
    items = {item.id: item for item in attempt.items}
    for entry in answers:
        item = items.get(entry.question_id)
        if item is None:
            raise HTTPException(422, "Question étrangère à cette tentative.")
        if any(isinstance(a, str) and (len(a) > 300 or "\x00" in a) for a in entry.answer):
            raise HTTPException(422, "Réponse trop longue ou invalide.")
        if accepts_answer(item):  # hors délai : la réponse déjà enregistrée est conservée
            item.answer = entry.answer or None


def window_state(target: Lesson | Exam) -> str:
    now = utcnow()
    if target.opens_at and now < target.opens_at:
        return "upcoming"
    if target.closes_at and now >= target.closes_at:
        return "closed"
    return "open"


def check_window(target: Lesson | Exam) -> None:
    state = window_state(target)
    if state != "open":
        raise HTTPException(409, "Ce test n'est pas encore ouvert." if state == "upcoming" else "Ce test est fermé.")


def is_late(attempt: Attempt) -> bool:
    if attempt.deadline_at is None:
        return False
    return utcnow() > attempt.deadline_at + timedelta(seconds=get_settings().answer_grace_seconds)


def close_if_expired(attempt: Attempt) -> bool:
    """Temps général dépassé : on corrige avec les seules réponses enregistrées à temps."""
    if attempt.status == "in_progress" and is_late(attempt):
        grade(attempt, expired=True)
        return True
    return False


async def close_all_expired(db: AsyncSession) -> None:
    query = (select(Attempt).where(Attempt.status == "in_progress", Attempt.deadline_at < utcnow())
             .with_for_update(skip_locked=True))
    if any([close_if_expired(a) for a in await db.scalars(query)]):
        await db.commit()


def grade(attempt: Attempt, expired: bool = False) -> None:
    score = total = Decimal(0)
    for item in attempt.items:
        points = Decimal(str(item.snapshot["points"]))
        item.is_correct = is_correct(item.snapshot, item.answer)
        item.earned_points = points if item.is_correct else Decimal(0)
        score += item.earned_points
        total += points
    attempt.score, attempt.max_score = score, total
    attempt.status = "expired" if expired else "submitted"
    attempt.submitted_at = attempt.deadline_at if expired else utcnow()


def summary(attempt: Attempt) -> dict:
    done = attempt.status != "in_progress"
    target = attempt.exam if attempt.mode == "exam" else attempt.lesson
    ecue = target.ecue
    return {
        "id": attempt.id,
        "mode": attempt.mode,
        "title": target.title,
        "ecue_code": ecue.code,
        "ecue_title": ecue.title,
        "status": attempt.status,
        "started_at": attempt.started_at,
        "submitted_at": attempt.submitted_at,
        "score": float(attempt.score) if done else None,
        "max_score": float(attempt.max_score) if done else None,
        "score_20": round(float(attempt.score / attempt.max_score * 20), 2) if done and attempt.max_score else None,
    }


def item_view(item: AttemptQuestion, done: bool) -> dict:
    s = item.snapshot
    view = {"id": item.id, "position": item.position, "type": s["type"], "points": s["points"],
            "time_limit_seconds": time_limit(item), "remaining_seconds": None if done else remaining_seconds(item),
            "locked": bool(not done and time_limit(item) and not item.opened_at)}
    if view["locked"]:
        return view  # l'énoncé reste caché tant que le chrono n'est pas lancé
    return view | {"statement": s["statement"], "options": s["options"], "answer": item.answer}


def detail(attempt: Attempt, as_admin: bool = False) -> dict:
    """Vue d'une tentative. Les réponses attendues ne sortent jamais avant la soumission."""
    done = attempt.status != "in_progress"
    reveal = done and (attempt.show_correction or as_admin)
    result = summary(attempt)
    result["show_correction"] = reveal
    result["remaining_seconds"] = (
        max(0, round((attempt.deadline_at - utcnow()).total_seconds()))
        if attempt.deadline_at and not done else None
    )
    result["total_questions"] = len(attempt.items)
    result["correct_count"] = sum(bool(i.is_correct) for i in attempt.items) if done else None
    result["questions"] = []
    if done and not reveal:
        return result
    for item in attempt.items:
        view = item_view(item, done)
        if reveal:
            s = item.snapshot
            view["is_correct"] = item.is_correct
            view["correct_answers"] = s["correct_answers"]
            view["explanation"] = s["explanation"] if (attempt.show_explanations or as_admin) else ""
        result["questions"].append(view)
    return result
