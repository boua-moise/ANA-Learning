import csv
import io
import secrets

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import require_admin
from app.core.security import hash_password
from app.database import get_db
from app.models import (AdminLog, Attempt, Ecue, Establishment, Exam, ExamLesson, ImportLog, Lesson,
                        Question, User)
from app.schemas import EcueIn, EstablishmentIn, ExamIn, LessonIn, QuestionIn
from app.services import audit, importer, quiz
from app.services.questions import validate_question

router = APIRouter(prefix="/admin", tags=["Administration"], dependencies=[Depends(require_admin)])


def get_or_404(db: Session, model, ident: int):
    row = db.get(model, ident)
    if not row:
        raise HTTPException(404, "Élément introuvable.")
    return row


def commit(db: Session, conflict: str = "Ce code ou ce nom est déjà utilisé.") -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, conflict)


def count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


def columns(row) -> dict:
    return {c.key: getattr(row, c.key) for c in row.__table__.columns}


# ---------- Tableau de bord ----------
@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db)):
    logs = db.scalars(select(AdminLog).order_by(AdminLog.id.desc()).limit(10))
    return {
        "establishments": count(db, Establishment),
        "ecues": count(db, Ecue),
        "lessons": count(db, Lesson),
        "questions": count(db, Question),
        "students": count(db, User, User.role == "student"),
        "attempts": count(db, Attempt),
        "recent": [{"action": x.action, "details": x.details, "at": x.created_at} for x in logs],
    }


@router.get("/logs")
def logs(db: Session = Depends(get_db)):
    admin_rows = db.scalars(select(AdminLog).order_by(AdminLog.id.desc()).limit(200))
    import_rows = db.scalars(select(ImportLog).order_by(ImportLog.id.desc()).limit(100))
    return {
        "actions": [{"action": x.action, "details": x.details, "by": x.user.full_name, "at": x.created_at}
                    for x in admin_rows],
        "imports": [columns(x) for x in import_rows],
    }


# ---------- Établissements ----------
@router.get("/establishments")
def list_establishments(db: Session = Depends(get_db)):
    return [columns(e) for e in db.scalars(select(Establishment).order_by(Establishment.name))]


@router.post("/establishments", status_code=201)
def create_establishment(data: EstablishmentIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = Establishment(**data.model_dump())
    db.add(row)
    audit.log(db, admin, "Établissement créé", data.name)
    commit(db)
    return columns(row)


@router.patch("/establishments/{ident}")
def update_establishment(ident: int, data: EstablishmentIn, db: Session = Depends(get_db),
                         admin: User = Depends(require_admin)):
    row = get_or_404(db, Establishment, ident)
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    audit.log(db, admin, "Établissement modifié", data.name)
    commit(db)
    return columns(row)


@router.delete("/establishments/{ident}", status_code=204)
def delete_establishment(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = get_or_404(db, Establishment, ident)
    if count(db, Ecue, Ecue.establishment_id == ident) or count(db, User, User.establishment_id == ident):
        raise HTTPException(409, "Des ECUE ou des étudiants y sont rattachés : désactivez-le plutôt.")
    audit.log(db, admin, "Établissement supprimé", row.name)
    db.delete(row)
    commit(db)


# ---------- ECUE ----------
def ecue_view(db: Session, e: Ecue) -> dict:
    return columns(e) | {"establishment": e.establishment.name,
                         "lesson_count": count(db, Lesson, Lesson.ecue_id == e.id)}


@router.get("/ecues")
def list_ecues(db: Session = Depends(get_db)):
    return [ecue_view(db, e) for e in db.scalars(select(Ecue).order_by(Ecue.establishment_id, Ecue.code))]


@router.post("/ecues", status_code=201)
def create_ecue(data: EcueIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    get_or_404(db, Establishment, data.establishment_id)
    row = Ecue(**data.model_dump())
    db.add(row)
    audit.log(db, admin, "ECUE créé", data.code)
    commit(db, "Ce code existe déjà dans cet établissement.")
    return ecue_view(db, row)


@router.patch("/ecues/{ident}")
def update_ecue(ident: int, data: EcueIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = get_or_404(db, Ecue, ident)
    if data.establishment_id != row.establishment_id:
        raise HTTPException(409, "Un ECUE ne peut pas changer d'établissement (isolation des résultats).")
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    audit.log(db, admin, "ECUE modifié", data.code)
    commit(db, "Ce code existe déjà dans cet établissement.")
    return ecue_view(db, row)


@router.delete("/ecues/{ident}", status_code=204)
def delete_ecue(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = get_or_404(db, Ecue, ident)
    if count(db, Lesson, Lesson.ecue_id == ident) or count(db, Exam, Exam.ecue_id == ident):
        raise HTTPException(409, "Cet ECUE contient des leçons ou des examens : supprimez-les ou désactivez l'ECUE.")
    audit.log(db, admin, "ECUE supprimé", row.code)
    db.delete(row)
    commit(db)


# ---------- Leçons ----------
def lesson_view(db: Session, x: Lesson) -> dict:
    return columns(x) | {
        "ecue_code": x.ecue.code,
        "establishment": x.ecue.establishment.name,
        "total_questions": count(db, Question, Question.lesson_id == x.id),
        "active_questions": count(db, Question, Question.lesson_id == x.id, Question.is_active),
    }


@router.get("/lessons")
def list_lessons(ecue_id: int | None = None, db: Session = Depends(get_db)):
    query = select(Lesson).order_by(Lesson.ecue_id, Lesson.position, Lesson.id)
    if ecue_id:
        query = query.where(Lesson.ecue_id == ecue_id)
    return [lesson_view(db, x) for x in db.scalars(query)]


@router.post("/lessons", status_code=201)
def create_lesson(data: LessonIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    get_or_404(db, Ecue, data.ecue_id)
    row = Lesson(**data.model_dump())
    db.add(row)
    audit.log(db, admin, "Leçon créée", data.code)
    commit(db, "Ce code de leçon existe déjà dans cet ECUE.")
    return lesson_view(db, row)


@router.patch("/lessons/{ident}")
def update_lesson(ident: int, data: LessonIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = get_or_404(db, Lesson, ident)
    if data.ecue_id != row.ecue_id:
        raise HTTPException(409, "Une leçon ne peut pas changer d'ECUE.")
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    audit.log(db, admin, "Leçon modifiée", data.code)
    commit(db, "Ce code de leçon existe déjà dans cet ECUE.")
    return lesson_view(db, row)


@router.delete("/lessons/{ident}", status_code=204)
def delete_lesson(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = get_or_404(db, Lesson, ident)
    if count(db, Attempt, Attempt.lesson_id == ident) or count(db, ExamLesson, ExamLesson.lesson_id == ident):
        raise HTTPException(409, "Leçon utilisée par des tentatives ou un examen : désactivez-la plutôt.")
    audit.log(db, admin, "Leçon supprimée", row.code)
    db.delete(row)
    commit(db)


# ---------- Questions ----------
def question_view(q: Question) -> dict:
    return columns(q) | {"points": float(q.points)}


def checked_question(data: QuestionIn) -> dict:
    clean, errors = validate_question(data.model_dump())
    if errors:
        raise HTTPException(422, " ".join(errors))
    return clean


@router.get("/lessons/{ident}/questions")
def list_questions(ident: int, db: Session = Depends(get_db)):
    get_or_404(db, Lesson, ident)
    rows = db.scalars(select(Question).where(Question.lesson_id == ident).order_by(Question.id))
    return [question_view(q) for q in rows]


@router.post("/lessons/{ident}/questions", status_code=201)
def create_question(ident: int, data: QuestionIn, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    get_or_404(db, Lesson, ident)
    row = Question(lesson_id=ident, **checked_question(data))
    db.add(row)
    audit.log(db, admin, "Question créée", row.statement[:80])
    commit(db)
    return question_view(row)


@router.patch("/questions/{ident}")
def update_question(ident: int, data: QuestionIn, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    row = get_or_404(db, Question, ident)
    for key, value in checked_question(data).items():
        setattr(row, key, value)
    audit.log(db, admin, "Question modifiée", row.statement[:80])
    commit(db)
    return question_view(row)


@router.delete("/questions/{ident}", status_code=204)
def delete_question(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    row = get_or_404(db, Question, ident)
    audit.log(db, admin, "Question supprimée", row.statement[:80])
    db.delete(row)  # Les tentatives passées gardent leur copie de la question.
    commit(db)


# ---------- Import JSON ----------
def read_upload(file: UploadFile) -> bytes:
    return file.file.read(get_settings().max_import_bytes + 1)


def report(result: dict) -> dict:
    return {
        "valid_count": len(result["valid"]),
        "invalid": result["invalid"],
        "duplicates": result["duplicates"],
        "preview": [{k: q[k] for k in ("type", "statement", "options", "correct_answers")}
                    | {"points": float(q["points"])} for q in result["valid"]],
    }


@router.post("/imports/preview")
def preview_import(lesson_id: int = Form(), mode: str = Form("append", pattern="^(append|replace)$"),
                   file: UploadFile = File(), db: Session = Depends(get_db)):
    lesson = get_or_404(db, Lesson, lesson_id)
    try:
        return report(importer.analyse(db, lesson, read_upload(file), mode))
    except importer.ImportRejected as exc:
        raise HTTPException(422, str(exc))


@router.post("/imports/confirm")
def confirm_import(lesson_id: int = Form(), mode: str = Form("append", pattern="^(append|replace)$"),
                   file: UploadFile = File(), db: Session = Depends(get_db),
                   admin: User = Depends(require_admin)):
    lesson = get_or_404(db, Lesson, lesson_id)
    db.execute(select(Lesson.id).where(Lesson.id == lesson_id).with_for_update())
    name = (file.filename or "import.json")[:255]
    entry = ImportLog(user_id=admin.id, lesson_id=lesson.id, filename=name, mode=mode, status="rejected")
    try:
        result = importer.analyse(db, lesson, read_upload(file), mode)
    except importer.ImportRejected as exc:
        db.add(entry)
        db.commit()
        raise HTTPException(422, str(exc))
    entry.invalid, entry.skipped = len(result["invalid"]), len(result["duplicates"])
    if result["invalid"] or not result["valid"]:
        db.add(entry)
        db.commit()
        raise HTTPException(422, "Import refusé : corrigez les questions invalides (ou aucune question nouvelle).")
    # Une seule transaction : tout est enregistré, ou rien.
    if mode == "replace":
        for old in db.scalars(select(Question).where(Question.lesson_id == lesson.id)):
            db.delete(old)
    db.add_all([Question(lesson_id=lesson.id, **q) for q in result["valid"]])
    entry.status, entry.imported = "success", len(result["valid"])
    db.add(entry)
    audit.log(db, admin, "Import JSON", f"{name} → {lesson.code} : {entry.imported} question(s), mode {mode}")
    commit(db)
    return {"imported": entry.imported, "skipped": entry.skipped}


@router.get("/lessons/{ident}/export")
def export_questions(ident: int, db: Session = Depends(get_db)):
    lesson = get_or_404(db, Lesson, ident)
    rows = db.scalars(select(Question).where(Question.lesson_id == ident).order_by(Question.id))
    return {
        "ecue_code": lesson.ecue.code, "lesson_code": lesson.code, "title": lesson.title,
        "questions": [{"type": q.type, "statement": q.statement, "options": q.options,
                       "correct_answers": q.correct_answers, "explanation": q.explanation,
                       "points": float(q.points), "is_active": q.is_active} for q in rows],
    }


# ---------- Examens ----------
def exam_view(db: Session, e: Exam) -> dict:
    return columns(e) | {
        "ecue_code": e.ecue.code,
        "establishment": e.ecue.establishment.name,
        "parts": [{"lesson_id": p.lesson_id, "question_count": p.question_count} for p in e.parts],
        "question_count": sum(p.question_count for p in e.parts),
    }


def apply_exam(db: Session, exam: Exam, data: ExamIn) -> None:
    seen = set()
    for part in data.parts:
        lesson = db.get(Lesson, part.lesson_id)
        if not lesson or lesson.ecue_id != data.ecue_id or part.lesson_id in seen:
            raise HTTPException(422, "Chaque leçon doit appartenir à l'ECUE et n'apparaître qu'une fois.")
        seen.add(part.lesson_id)
        available = count(db, Question, Question.lesson_id == lesson.id, Question.is_active)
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
def list_exams(db: Session = Depends(get_db)):
    return [exam_view(db, e) for e in db.scalars(select(Exam).order_by(Exam.ecue_id, Exam.title))]


@router.post("/exams", status_code=201)
def create_exam(data: ExamIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    get_or_404(db, Ecue, data.ecue_id)
    exam = Exam()
    apply_exam(db, exam, data)
    db.add(exam)
    audit.log(db, admin, "Examen créé", data.title)
    commit(db)
    return exam_view(db, exam)


@router.patch("/exams/{ident}")
def update_exam(ident: int, data: ExamIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    exam = get_or_404(db, Exam, ident)
    if data.ecue_id != exam.ecue_id:
        raise HTTPException(409, "Un examen ne peut pas changer d'ECUE.")
    apply_exam(db, exam, data)
    audit.log(db, admin, "Examen modifié", data.title)
    commit(db)
    return exam_view(db, exam)


@router.delete("/exams/{ident}", status_code=204)
def delete_exam(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    exam = get_or_404(db, Exam, ident)
    if count(db, Attempt, Attempt.exam_id == ident):
        raise HTTPException(409, "Des étudiants ont déjà passé cet examen : dépubliez-le plutôt.")
    audit.log(db, admin, "Examen supprimé", exam.title)
    db.delete(exam)
    commit(db)


# ---------- Étudiants ----------
@router.get("/students")
def students(search: str = "", db: Session = Depends(get_db)):
    query = select(User).where(User.role == "student").order_by(User.full_name)
    if search:
        query = query.where(or_(User.full_name.icontains(search, autoescape=True),
                                User.email.icontains(search, autoescape=True)))
    return [{"id": u.id, "full_name": u.full_name, "email": u.email, "is_active": u.is_active,
             "establishment": u.establishment.name, "created_at": u.created_at}
            for u in db.scalars(query.limit(500))]


def get_student(db: Session, ident: int) -> User:
    user = get_or_404(db, User, ident)
    if user.role != "student":
        raise HTTPException(404, "Étudiant introuvable.")
    return user


@router.post("/students/{ident}/toggle")
def toggle_student(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    user = get_student(db, ident)
    user.is_active = not user.is_active
    audit.log(db, admin, "Compte activé" if user.is_active else "Compte désactivé", user.email)
    db.commit()
    return {"is_active": user.is_active}


@router.post("/students/{ident}/reset-password")
def reset_password(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    user = get_student(db, ident)
    temporary = secrets.token_urlsafe(9)
    user.password_hash = hash_password(temporary)
    user.token_version += 1
    audit.log(db, admin, "Accès réinitialisé", user.email)
    db.commit()
    return {"temporary_password": temporary}


# ---------- Résultats ----------
def results_query(establishment_id: int | None, ecue_id: int | None, mode: str | None):
    query = select(Attempt).join(User, Attempt.user_id == User.id).order_by(Attempt.started_at.desc())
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
def results(establishment_id: int | None = None, ecue_id: int | None = None, mode: str | None = None,
            db: Session = Depends(get_db)):
    quiz.close_all_expired(db)
    return [result_row(a) for a in db.scalars(results_query(establishment_id, ecue_id, mode).limit(1000))]


def safe_cell(value):
    """Empêche un tableur d'interpréter un texte saisi par un étudiant comme une formule."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@router.get("/results.csv")
def results_csv(establishment_id: int | None = None, ecue_id: int | None = None, mode: str | None = None,
                db: Session = Depends(get_db)):
    quiz.close_all_expired(db)
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    fields = ["establishment", "student", "email", "ecue_code", "mode", "title", "status",
              "score", "max_score", "score_20", "submitted_at"]
    writer.writerow(["Établissement", "Étudiant", "E-mail", "ECUE", "Mode", "Intitulé", "Statut",
                     "Points", "Total", "Note /20", "Soumis le (UTC)"])
    for attempt in db.scalars(results_query(establishment_id, ecue_id, mode)):
        row = result_row(attempt)
        writer.writerow([safe_cell(row[f]) for f in fields])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="resultats.csv"'})


@router.get("/attempts/{ident}")
def attempt_detail(ident: int, db: Session = Depends(get_db)):
    attempt = get_or_404(db, Attempt, ident)
    return quiz.detail(attempt, as_admin=True) | {"student": attempt.user.full_name}


@router.delete("/attempts/{ident}", status_code=204)
def delete_attempt(ident: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    attempt = get_or_404(db, Attempt, ident)
    audit.log(db, admin, "Tentative supprimée", f"{attempt.user.email} – tentative {attempt.id}")
    db.delete(attempt)
    db.commit()
