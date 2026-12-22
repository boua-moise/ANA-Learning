import random
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Attempt, AttemptQuestion, Exam, Lesson, Question, User, utcnow
from app.services.questions import is_correct

_random = random.SystemRandom()


def active_questions(db: Session, lesson_id: int) -> list[Question]:
    return list(db.scalars(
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
    }


def _draw(pool: list[Question], count: int | None, shuffle: bool) -> list[Question]:
    count = len(pool) if count is None else min(count, len(pool))
    if shuffle:
        return _random.sample(pool, count)
    return pool[:count]


def attempts_used(db: Session, user_id: int, **target) -> int:
    return db.scalar(select(func.count(Attempt.id)).filter_by(user_id=user_id, **target))


def _resume_or_check(db: Session, user: User, limit: int | None, **target) -> Attempt | None:
    # Verrou sur l'étudiant : deux démarrages simultanés ne contournent pas la limite.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    current = db.scalar(select(Attempt).filter_by(user_id=user.id, status="in_progress", **target))
    if current and not close_if_expired(db, current):
        return current
    if current:
        db.commit()
        db.execute(select(User.id).where(User.id == user.id).with_for_update())
    if limit is not None and attempts_used(db, user.id, **target) >= limit:
        raise HTTPException(409, "Nombre de tentatives autorisées atteint.")
    return None


def start_training(db: Session, user: User, lesson: Lesson) -> Attempt:
    current = _resume_or_check(db, user, lesson.max_attempts, lesson_id=lesson.id)
    if current:
        return current
    pool = active_questions(db, lesson.id)
    if not pool:
        raise HTTPException(409, "Cette leçon ne contient pas encore de question.")
    picked = _draw(pool, lesson.question_count, lesson.shuffle_questions)
    attempt = Attempt(user_id=user.id, mode="training", lesson_id=lesson.id,
                      show_correction=True, show_explanations=lesson.show_explanations)
    attempt.items = [
        AttemptQuestion(question_id=q.id, position=i, snapshot=_snapshot(q, lesson.shuffle_options))
        for i, q in enumerate(picked, start=1)
    ]
    db.add(attempt)
    db.commit()
    return attempt


def start_exam(db: Session, user: User, exam: Exam) -> Attempt:
    current = _resume_or_check(db, user, exam.max_attempts, exam_id=exam.id)
    if current:
        return current
    picked: list[Question] = []
    for part in sorted(exam.parts, key=lambda p: (p.lesson.position, p.lesson_id)):
        pool = active_questions(db, part.lesson_id)
        if len(pool) < part.question_count:
            raise HTTPException(409, "Cet examen est momentanément indisponible (questions insuffisantes).")
        picked += _draw(pool, part.question_count, exam.shuffle_questions)
    if exam.shuffle_questions:
        _random.shuffle(picked)
    now = utcnow()
    attempt = Attempt(
        user_id=user.id, mode="exam", exam_id=exam.id, started_at=now,
        deadline_at=now + timedelta(minutes=exam.duration_minutes) if exam.duration_minutes else None,
        show_correction=exam.show_correction, show_explanations=exam.show_correction,
    )
    attempt.items = [
        AttemptQuestion(question_id=q.id, position=i, snapshot=_snapshot(q, exam.shuffle_options))
        for i, q in enumerate(picked, start=1)
    ]
    db.add(attempt)
    db.commit()
    return attempt


def is_late(attempt: Attempt) -> bool:
    if attempt.deadline_at is None:
        return False
    return utcnow() > attempt.deadline_at + timedelta(seconds=get_settings().exam_grace_seconds)


def save_answers(attempt: Attempt, answers) -> None:
    items = {item.id: item for item in attempt.items}
    for entry in answers:
        item = items.get(entry.question_id)
        if item is None:
            raise HTTPException(422, "Question étrangère à cette tentative.")
        if any(isinstance(a, str) and (len(a) > 300 or "\x00" in a) for a in entry.answer):
            raise HTTPException(422, "Réponse trop longue ou invalide.")
        item.answer = entry.answer or None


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


def close_if_expired(db: Session, attempt: Attempt) -> bool:
    """Corrige, avec les seules réponses enregistrées à temps, une tentative dont le délai est dépassé."""
    if attempt.status == "in_progress" and is_late(attempt):
        grade(attempt, expired=True)
        return True
    return False


def close_all_expired(db: Session) -> None:
    query = (select(Attempt).where(Attempt.status == "in_progress", Attempt.deadline_at < utcnow())
             .with_for_update(skip_locked=True))
    if any([close_if_expired(db, a) for a in db.scalars(query)]):
        db.commit()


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


def detail(attempt: Attempt, as_admin: bool = False) -> dict:
    """Vue d'une tentative. Les réponses attendues ne sortent jamais avant la soumission."""
    done = attempt.status != "in_progress"
    reveal = done and (attempt.show_correction or as_admin)
    result = summary(attempt)
    result["show_correction"] = reveal
    result["deadline_at"] = attempt.deadline_at
    result["remaining_seconds"] = (
        max(0, int((attempt.deadline_at - utcnow()).total_seconds()))
        if attempt.deadline_at and not done else None
    )
    result["total_questions"] = len(attempt.items)
    result["correct_count"] = sum(bool(i.is_correct) for i in attempt.items) if done else None
    result["questions"] = []
    if done and not reveal:
        return result
    for item in attempt.items:
        s = item.snapshot
        view = {"id": item.id, "position": item.position, "type": s["type"], "statement": s["statement"],
                "options": s["options"], "points": s["points"], "answer": item.answer}
        if reveal:
            view["is_correct"] = item.is_correct
            view["correct_answers"] = s["correct_answers"]
            view["explanation"] = s["explanation"] if (attempt.show_explanations or as_admin) else ""
        result["questions"].append(view)
    return result
