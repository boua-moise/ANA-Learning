import csv
import io
import secrets

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.deps import require_admin, require_manager, require_principal
from app.core.security import hash_password
from app.database import get_db
from app.models import (AdminLog, Attempt, Ecue, Establishment, Exam, ExamLesson, ImportLog, Lesson,
                        Question, User)
from app.schemas import AdminIn, AdminScope, EcueIn, EstablishmentIn, ExamIn, LessonIn, QuestionIn
from app.services import audit, importer, quiz
from app.services.questions import validate_question

router = APIRouter(prefix="/admin", tags=["Administration"], dependencies=[Depends(require_admin)])


def is_principal(admin: User) -> bool:
    return admin.role == "super_admin"


def managed_ids(admin: User) -> set[int]:
    return {e.id for e in admin.managed}


def scoped(query, column, admin: User):
    """Restreint une liste aux établissements de l'administrateur."""
    return query if is_principal(admin) else query.where(column.in_(managed_ids(admin)))


def ecues_in_scope(admin: User):
    return scoped(select(Ecue.id), Ecue.establishment_id, admin)


async def establishment_of(db: AsyncSession, row) -> int | None:
    if isinstance(row, Establishment):
        return row.id
    if isinstance(row, (Ecue, User)):
        return row.establishment_id
    if isinstance(row, (Lesson, Exam)):
        return row.ecue.establishment_id
    if isinstance(row, Question):
        return (await db.get(Lesson, row.lesson_id)).ecue.establishment_id
    if isinstance(row, Attempt):
        return row.user.establishment_id
    raise TypeError(type(row))


async def get_or_404(db: AsyncSession, model, ident: int, admin: User):
    row = await db.get(model, ident)
    # Hors périmètre = introuvable : on ne révèle pas l'existence des données des autres.
    if not row or not (is_principal(admin) or await establishment_of(db, row) in managed_ids(admin)):
        raise HTTPException(404, "Élément introuvable.")
    return row


async def commit(db: AsyncSession, conflict: str = "Ce code ou ce nom est déjà utilisé.") -> None:
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, conflict)


async def count(db: AsyncSession, model, *where) -> int:
    return await db.scalar(select(func.count()).select_from(model).where(*where))


async def reload(db: AsyncSession, row):
    return await db.get(type(row), row.id, populate_existing=True)


def columns(row) -> dict:
    return {c.key: getattr(row, c.key) for c in row.__table__.columns}


# ---------- Tableau de bord ----------
async def visible_authors(db: AsyncSession, admin: User) -> set[int]:
    """Auteurs dont on voit l'historique : soi-même et les comptes que l'on gère."""
    ids = {admin.id}
    if admin.role == "school_admin":
        ids |= {u.id for u in await manageable(db, admin)}
    return ids


async def log_query(db: AsyncSession, model, admin: User):
    query = select(model).order_by(model.id.desc())
    if not is_principal(admin):
        query = query.where(model.user_id.in_(await visible_authors(db, admin)))
    return query


@router.get("/dashboard")
async def dashboard(db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    logs = await db.scalars((await log_query(db, AdminLog, admin)).limit(10))
    lessons = select(Lesson.id).where(Lesson.ecue_id.in_(ecues_in_scope(admin)))
    students = scoped(select(User.id).where(User.role == "student"), User.establishment_id, admin)

    async def total(query) -> int:
        return await db.scalar(select(func.count()).select_from(query.subquery()))

    return {
        "establishments": await total(scoped(select(Establishment.id), Establishment.id, admin)),
        "ecues": await total(ecues_in_scope(admin)),
        "lessons": await total(lessons),
        "questions": await total(select(Question.id).where(Question.lesson_id.in_(lessons))),
        "students": await total(students),
        "attempts": await total(select(Attempt.id).where(Attempt.user_id.in_(students))),
        "recent": [{"action": x.action, "details": x.details, "at": x.created_at} for x in logs],
    }


@router.get("/logs")
async def logs(db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    admin_rows = await db.scalars((await log_query(db, AdminLog, admin)).limit(200))
    import_rows = await db.scalars((await log_query(db, ImportLog, admin)).limit(100))
    return {
        "actions": [{"action": x.action, "details": x.details, "by": x.user.full_name, "at": x.created_at}
                    for x in admin_rows],
        "imports": [columns(x) for x in import_rows],
    }


# ---------- Établissements ----------
@router.get("/establishments")
async def list_establishments(db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    return [columns(e) for e in await db.scalars(scoped(select(Establishment).order_by(Establishment.name), Establishment.id, admin))]


@router.post("/establishments", status_code=201, dependencies=[Depends(require_principal)])
async def create_establishment(data: EstablishmentIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = Establishment(**data.model_dump())
    db.add(row)
    audit.log(db, admin, "Établissement créé", data.name)
    await commit(db)
    return columns(row)


@router.patch("/establishments/{ident}", dependencies=[Depends(require_principal)])
async def update_establishment(ident: int, data: EstablishmentIn, db: AsyncSession = Depends(get_db),
                         admin: User = Depends(require_admin)):
    row = await get_or_404(db, Establishment, ident, admin)
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    audit.log(db, admin, "Établissement modifié", data.name)
    await commit(db)
    return columns(row)


@router.delete("/establishments/{ident}", status_code=204, dependencies=[Depends(require_principal)])
async def delete_establishment(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = await get_or_404(db, Establishment, ident, admin)
    if await count(db, Ecue, Ecue.establishment_id == ident) or await count(db, User, User.establishment_id == ident):
        raise HTTPException(409, "Des ECUE ou des étudiants y sont rattachés : désactivez-le plutôt.")
    audit.log(db, admin, "Établissement supprimé", row.name)
    await db.delete(row)
    await commit(db)


# ---------- ECUE ----------
async def ecue_view(db: AsyncSession, e: Ecue) -> dict:
    return columns(e) | {"establishment": e.establishment.name,
                         "lesson_count": await count(db, Lesson, Lesson.ecue_id == e.id)}


@router.get("/ecues")
async def list_ecues(db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    return [await ecue_view(db, e) for e in await db.scalars(scoped(select(Ecue).order_by(Ecue.establishment_id, Ecue.code), Ecue.establishment_id, admin))]


@router.post("/ecues", status_code=201)
async def create_ecue(data: EcueIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    await get_or_404(db, Establishment, data.establishment_id, admin)
    row = Ecue(**data.model_dump())
    db.add(row)
    audit.log(db, admin, "ECUE créé", data.code)
    await commit(db, "Ce code existe déjà dans cet établissement.")
    return await ecue_view(db, await reload(db, row))


@router.patch("/ecues/{ident}")
async def update_ecue(ident: int, data: EcueIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = await get_or_404(db, Ecue, ident, admin)
    if data.establishment_id != row.establishment_id:
        raise HTTPException(409, "Un ECUE ne peut pas changer d'établissement (isolation des résultats).")
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    audit.log(db, admin, "ECUE modifié", data.code)
    await commit(db, "Ce code existe déjà dans cet établissement.")
    return await ecue_view(db, await reload(db, row))


@router.delete("/ecues/{ident}", status_code=204)
async def delete_ecue(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = await get_or_404(db, Ecue, ident, admin)
    if await count(db, Lesson, Lesson.ecue_id == ident) or await count(db, Exam, Exam.ecue_id == ident):
        raise HTTPException(409, "Cet ECUE contient des leçons ou des examens : supprimez-les ou désactivez l'ECUE.")
    audit.log(db, admin, "ECUE supprimé", row.code)
    await db.delete(row)
    await commit(db)


# ---------- Leçons ----------
async def lesson_view(db: AsyncSession, x: Lesson) -> dict:
    return columns(x) | {
        "ecue_code": x.ecue.code,
        "establishment": x.ecue.establishment.name,
        "total_questions": await count(db, Question, Question.lesson_id == x.id),
        "active_questions": await count(db, Question, Question.lesson_id == x.id, Question.is_active),
    }


@router.get("/lessons")
async def list_lessons(ecue_id: int | None = None, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    query = select(Lesson).order_by(Lesson.ecue_id, Lesson.position, Lesson.id)
    query = query.where(Lesson.ecue_id.in_(ecues_in_scope(admin)))
    if ecue_id:
        query = query.where(Lesson.ecue_id == ecue_id)
    return [await lesson_view(db, x) for x in await db.scalars(query)]


@router.post("/lessons", status_code=201)
async def create_lesson(data: LessonIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    await get_or_404(db, Ecue, data.ecue_id, admin)
    row = Lesson(**data.model_dump())
    db.add(row)
    audit.log(db, admin, "Leçon créée", data.code)
    await commit(db, "Ce code de leçon existe déjà dans cet ECUE.")
    return await lesson_view(db, await reload(db, row))


@router.patch("/lessons/{ident}")
async def update_lesson(ident: int, data: LessonIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = await get_or_404(db, Lesson, ident, admin)
    if data.ecue_id != row.ecue_id:
        raise HTTPException(409, "Une leçon ne peut pas changer d'ECUE.")
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    audit.log(db, admin, "Leçon modifiée", data.code)
    await commit(db, "Ce code de leçon existe déjà dans cet ECUE.")
    return await lesson_view(db, await reload(db, row))


@router.delete("/lessons/{ident}", status_code=204)
async def delete_lesson(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = await get_or_404(db, Lesson, ident, admin)
    if await count(db, Attempt, Attempt.lesson_id == ident) or await count(db, ExamLesson, ExamLesson.lesson_id == ident):
        raise HTTPException(409, "Leçon utilisée par des tentatives ou un examen : désactivez-la plutôt.")
    audit.log(db, admin, "Leçon supprimée", row.code)
    await db.delete(row)
    await commit(db)


# ---------- Questions ----------
def question_view(q: Question) -> dict:
    return columns(q) | {"points": float(q.points)}


def checked_question(data: QuestionIn) -> dict:
    clean, errors = validate_question(data.model_dump())
    if errors:
        raise HTTPException(422, " ".join(errors))
    return clean


@router.get("/lessons/{ident}/questions")
async def list_questions(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    await get_or_404(db, Lesson, ident, admin)
    rows = await db.scalars(select(Question).where(Question.lesson_id == ident).order_by(Question.id))
    return [question_view(q) for q in rows]


@router.post("/lessons/{ident}/questions", status_code=201)
async def create_question(ident: int, data: QuestionIn, db: AsyncSession = Depends(get_db),
                    admin: User = Depends(require_admin)):
    await get_or_404(db, Lesson, ident, admin)
    row = Question(lesson_id=ident, **checked_question(data))
    db.add(row)
    audit.log(db, admin, "Question créée", row.statement[:80])
    await commit(db)
    return question_view(row)


@router.patch("/questions/{ident}")
async def update_question(ident: int, data: QuestionIn, db: AsyncSession = Depends(get_db),
                    admin: User = Depends(require_admin)):
    row = await get_or_404(db, Question, ident, admin)
    for key, value in checked_question(data).items():
        setattr(row, key, value)
    audit.log(db, admin, "Question modifiée", row.statement[:80])
    await commit(db)
    return question_view(row)


@router.delete("/questions/{ident}", status_code=204)
async def delete_question(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    row = await get_or_404(db, Question, ident, admin)
    audit.log(db, admin, "Question supprimée", row.statement[:80])
    await db.delete(row)  # Les tentatives passées gardent leur copie de la question.
    await commit(db)


# ---------- Import JSON ----------
def read_upload(file: UploadFile) -> bytes:
    return file.file.read(get_settings().max_import_bytes + 1)


def report(result: dict) -> dict:
    return {
        "valid_count": len(result["valid"]),
        "invalid": result["invalid"],
        "duplicates": result["duplicates"],
        "preview": [{k: q[k] for k in ("type", "statement", "options", "correct_answers")}
                    | {"points": float(q["points"]), "time_limit_seconds": q["time_limit_seconds"]} for q in result["valid"]],
    }


@router.post("/imports/preview")
async def preview_import(lesson_id: int = Form(), mode: str = Form("append", pattern="^(append|replace)$"),
                   file: UploadFile = File(), db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    lesson = await get_or_404(db, Lesson, lesson_id, admin)
    try:
        return report(await importer.analyse(db, lesson, read_upload(file), mode))
    except importer.ImportRejected as exc:
        raise HTTPException(422, str(exc))


@router.post("/imports/confirm")
async def confirm_import(lesson_id: int = Form(), mode: str = Form("append", pattern="^(append|replace)$"),
                   file: UploadFile = File(), db: AsyncSession = Depends(get_db),
                   admin: User = Depends(require_admin)):
    lesson = await get_or_404(db, Lesson, lesson_id, admin)
    await db.execute(select(Lesson.id).where(Lesson.id == lesson_id).with_for_update())
    name = (file.filename or "import.json")[:255]
    entry = ImportLog(user_id=admin.id, lesson_id=lesson.id, filename=name, mode=mode, status="rejected")
    try:
        result = await importer.analyse(db, lesson, read_upload(file), mode)
    except importer.ImportRejected as exc:
        db.add(entry)
        await db.commit()
        raise HTTPException(422, str(exc))
    entry.invalid, entry.skipped = len(result["invalid"]), len(result["duplicates"])
    if result["invalid"] or not result["valid"]:
        db.add(entry)
        await db.commit()
        raise HTTPException(422, "Import refusé : corrigez les questions invalides (ou aucune question nouvelle).")
    # Une seule transaction : tout est enregistré, ou rien.
    if mode == "replace":
        for old in await db.scalars(select(Question).where(Question.lesson_id == lesson.id)):
            await db.delete(old)
    db.add_all([Question(lesson_id=lesson.id, **q) for q in result["valid"]])
    entry.status, entry.imported = "success", len(result["valid"])
    db.add(entry)
    audit.log(db, admin, "Import JSON", f"{name} → {lesson.code} : {entry.imported} question(s), mode {mode}")
    await commit(db)
    return {"imported": entry.imported, "skipped": entry.skipped}


@router.get("/lessons/{ident}/export")
async def export_questions(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    lesson = await get_or_404(db, Lesson, ident, admin)
    rows = await db.scalars(select(Question).where(Question.lesson_id == ident).order_by(Question.id))
    return {
        "ecue_code": lesson.ecue.code, "lesson_code": lesson.code, "title": lesson.title,
        "questions": [{"type": q.type, "statement": q.statement, "options": q.options,
                       "correct_answers": q.correct_answers, "explanation": q.explanation,
                       "points": float(q.points), "time_limit_seconds": q.time_limit_seconds,
                       "is_active": q.is_active} for q in rows],
    }


# ---------- Examens ----------
async def exam_view(db: AsyncSession, e: Exam) -> dict:
    return columns(e) | {
        "ecue_code": e.ecue.code,
        "establishment": e.ecue.establishment.name,
        "parts": [{"lesson_id": p.lesson_id, "question_count": p.question_count} for p in e.parts],
        "question_count": sum(p.question_count for p in e.parts),
    }


async def apply_exam(db: AsyncSession, exam: Exam, data: ExamIn) -> None:
    seen = set()
    for part in data.parts:
        lesson = await db.get(Lesson, part.lesson_id)
        if not lesson or lesson.ecue_id != data.ecue_id or part.lesson_id in seen:
            raise HTTPException(422, "Chaque leçon doit appartenir à l'ECUE et n'apparaître qu'une fois.")
        seen.add(part.lesson_id)
        available = await count(db, Question, Question.lesson_id == lesson.id, Question.is_active)
        if part.question_count > available:
            raise HTTPException(422, f"« {lesson.title} » ne compte que {available} question(s) active(s).")
    for key, value in data.model_dump(exclude={"parts"}).items():
        setattr(exam, key, value)
    existing = {p.lesson_id: p for p in exam.parts}
    exam.parts = [existing.get(p.lesson_id) or ExamLesson(lesson_id=p.lesson_id, question_count=p.question_count)
                  for p in data.parts]
    for row, part in zip(exam.parts, data.parts):
        row.question_count = part.question_count


@router.get("/exams")
async def list_exams(db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    return [await exam_view(db, e) for e in await db.scalars(select(Exam).where(Exam.ecue_id.in_(ecues_in_scope(admin)))
                                                        .order_by(Exam.ecue_id, Exam.title))]


@router.post("/exams", status_code=201)
async def create_exam(data: ExamIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    await get_or_404(db, Ecue, data.ecue_id, admin)
    exam = Exam()
    await apply_exam(db, exam, data)
    db.add(exam)
    audit.log(db, admin, "Examen créé", data.title)
    await commit(db)
    return await exam_view(db, await reload(db, exam))


@router.patch("/exams/{ident}")
async def update_exam(ident: int, data: ExamIn, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    exam = await get_or_404(db, Exam, ident, admin)
    if data.ecue_id != exam.ecue_id:
        raise HTTPException(409, "Un examen ne peut pas changer d'ECUE.")
    await apply_exam(db, exam, data)
    audit.log(db, admin, "Examen modifié", data.title)
    await commit(db)
    return await exam_view(db, await reload(db, exam))


@router.delete("/exams/{ident}", status_code=204)
async def delete_exam(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    exam = await get_or_404(db, Exam, ident, admin)
    if await count(db, Attempt, Attempt.exam_id == ident):
        raise HTTPException(409, "Des étudiants ont déjà passé cet examen : dépubliez-le plutôt.")
    audit.log(db, admin, "Examen supprimé", exam.title)
    await db.delete(exam)
    await commit(db)


# ---------- Étudiants ----------
@router.get("/students")
async def students(search: str = "", db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    query = scoped(select(User).where(User.role == "student").order_by(User.full_name), User.establishment_id, admin)
    if search:
        query = query.where(or_(User.full_name.icontains(search, autoescape=True),
                                User.email.icontains(search, autoescape=True)))
    return [{"id": u.id, "full_name": u.full_name, "email": u.email, "is_active": u.is_active,
             "establishment": u.establishment.name, "created_at": u.created_at}
            for u in await db.scalars(query.limit(500))]


async def get_student(db: AsyncSession, ident: int, admin: User) -> User:
    user = await get_or_404(db, User, ident, admin)
    if user.role != "student":
        raise HTTPException(404, "Étudiant introuvable.")
    return user


@router.post("/students/{ident}/toggle")
async def toggle_student(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    user = await get_student(db, ident, admin)
    user.is_active = not user.is_active
    audit.log(db, admin, "Compte activé" if user.is_active else "Compte désactivé", user.email)
    await db.commit()
    return {"is_active": user.is_active}


@router.post("/students/{ident}/reset-password")
async def reset_password(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    user = await get_student(db, ident, admin)
    temporary = secrets.token_urlsafe(9)
    user.password_hash = await run_in_threadpool(hash_password, temporary)
    user.token_version += 1
    audit.log(db, admin, "Accès réinitialisé", user.email)
    await db.commit()
    return {"temporary_password": temporary}


# ---------- Comptes administrateurs ----------
def can_manage(manager: User, target: User) -> bool:
    if target.role in ("student", "super_admin"):
        return False
    if is_principal(manager):
        return True
    # Un super admin d'établissement ne gère que des admins entièrement dans son périmètre :
    # sinon, réinitialiser leur mot de passe lui ouvrirait d'autres établissements.
    return (manager.role == "school_admin" and target.role == "admin"
            and bool(target.managed) and managed_ids(target) <= managed_ids(manager))


async def manageable(db: AsyncSession, manager: User) -> list[User]:
    rows = await db.scalars(select(User).where(User.role.in_(("admin", "school_admin"))).order_by(User.full_name))
    return [u for u in rows if can_manage(manager, u)]


async def get_managed_admin(db: AsyncSession, ident: int, manager: User) -> User:
    user = await db.get(User, ident)
    if not user or not can_manage(manager, user):
        raise HTTPException(404, "Administrateur introuvable.")
    return user


async def checked_scope(db: AsyncSession, data: AdminScope, manager: User) -> list[Establishment]:
    ids = set(data.establishment_ids)
    if not is_principal(manager) and (data.role != "admin" or not ids <= managed_ids(manager)):
        raise HTTPException(403, "Vous ne pouvez créer que des admins pour vos établissements.")
    rows = list(await db.scalars(select(Establishment).where(Establishment.id.in_(ids))))
    if len(rows) != len(ids):
        raise HTTPException(422, "Établissement inconnu.")
    return rows


@router.get("/admins")
async def list_admins(db: AsyncSession = Depends(get_db), manager: User = Depends(require_manager)):
    return [{"id": u.id, "full_name": u.full_name, "email": u.email, "role": u.role, "is_active": u.is_active,
             "establishment_ids": [e.id for e in u.managed], "establishments": [e.name for e in u.managed]}
            for u in await manageable(db, manager)]


@router.post("/admins", status_code=201)
async def create_admin_account(data: AdminIn, db: AsyncSession = Depends(get_db),
                               manager: User = Depends(require_manager)):
    schools = await checked_scope(db, data, manager)
    user = User(full_name=data.full_name, email=data.email, role=data.role, managed=schools,
                password_hash=await run_in_threadpool(hash_password, data.password))
    db.add(user)
    audit.log(db, manager, "Administrateur créé", f"{data.email} ({', '.join(e.name for e in schools)})")
    await commit(db, "Un compte existe déjà avec cette adresse e-mail.")
    return {"id": user.id}


@router.patch("/admins/{ident}")
async def update_admin(ident: int, data: AdminScope, db: AsyncSession = Depends(get_db),
                       manager: User = Depends(require_manager)):
    user = await get_managed_admin(db, ident, manager)
    schools = await checked_scope(db, data, manager)
    user.role, user.managed = data.role, schools
    audit.log(db, manager, "Droits modifiés", f"{user.email} ({', '.join(e.name for e in schools)})")
    await db.commit()
    return {"id": user.id}


@router.post("/admins/{ident}/toggle")
async def toggle_admin(ident: int, db: AsyncSession = Depends(get_db), manager: User = Depends(require_manager)):
    user = await get_managed_admin(db, ident, manager)
    user.is_active = not user.is_active
    audit.log(db, manager, "Administrateur activé" if user.is_active else "Administrateur désactivé", user.email)
    await db.commit()
    return {"is_active": user.is_active}


@router.post("/admins/{ident}/reset-password")
async def reset_admin_password(ident: int, db: AsyncSession = Depends(get_db),
                               manager: User = Depends(require_manager)):
    user = await get_managed_admin(db, ident, manager)
    temporary = secrets.token_urlsafe(12)
    user.password_hash = await run_in_threadpool(hash_password, temporary)
    user.token_version += 1
    audit.log(db, manager, "Accès administrateur réinitialisé", user.email)
    await db.commit()
    return {"temporary_password": temporary}


# ---------- Résultats ----------
def results_query(admin: User, establishment_id: int | None, ecue_id: int | None, mode: str | None):
    query = select(Attempt).join(User, Attempt.user_id == User.id).order_by(Attempt.started_at.desc())
    query = scoped(query, User.establishment_id, admin)
    if establishment_id:
        query = query.where(User.establishment_id == establishment_id)
    if ecue_id:
        query = query.where(or_(
            Attempt.lesson_id.in_(select(Lesson.id).where(Lesson.ecue_id == ecue_id)),
            Attempt.exam_id.in_(select(Exam.id).where(Exam.ecue_id == ecue_id))))
    if mode in ("training", "exam"):
        query = query.where(Attempt.mode == mode)
    return query


def result_row(a: Attempt) -> dict:
    return quiz.summary(a) | {"student": a.user.full_name, "email": a.user.email,
                              "establishment": a.user.establishment.name}


@router.get("/results")
async def results(establishment_id: int | None = None, ecue_id: int | None = None, mode: str | None = None,
            db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    await quiz.close_all_expired(db)
    return [result_row(a) for a in await db.scalars(results_query(admin, establishment_id, ecue_id, mode).limit(1000))]


def safe_cell(value):
    """Empêche un tableur d'interpréter un texte saisi par un étudiant comme une formule."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@router.get("/results.csv")
async def results_csv(establishment_id: int | None = None, ecue_id: int | None = None, mode: str | None = None,
                db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    await quiz.close_all_expired(db)
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    fields = ["establishment", "student", "email", "ecue_code", "mode", "title", "status",
              "score", "max_score", "score_20", "submitted_at"]
    writer.writerow(["Établissement", "Étudiant", "E-mail", "ECUE", "Mode", "Intitulé", "Statut",
                     "Points", "Total", "Note /20", "Soumis le (UTC)"])
    for attempt in await db.scalars(results_query(admin, establishment_id, ecue_id, mode)):
        row = result_row(attempt)
        writer.writerow([safe_cell(row[f]) for f in fields])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="resultats.csv"'})


@router.get("/attempts/{ident}")
async def attempt_detail(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    attempt = await get_or_404(db, Attempt, ident, admin)
    return quiz.detail(attempt, as_admin=True) | {"student": attempt.user.full_name}


@router.delete("/attempts/{ident}", status_code=204)
async def delete_attempt(ident: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    attempt = await get_or_404(db, Attempt, ident, admin)
    audit.log(db, admin, "Tentative supprimée", f"{attempt.user.email} – tentative {attempt.id}")
    await db.delete(attempt)
    await db.commit()
