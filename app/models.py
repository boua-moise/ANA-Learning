from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Numeric, String, Table, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Establishment(Base):
    __tablename__ = "establishments"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    is_active: Mapped[bool] = mapped_column(default=True)


# Établissements confiés à un administrateur.
admin_establishments = Table(
    "admin_establishments", Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("establishment_id", ForeignKey("establishments.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role in ('student','admin','school_admin','super_admin')", name="ck_user_role"),
        CheckConstraint("role <> 'student' or establishment_id is not null", name="ck_student_establishment"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="student")
    establishment_id: Mapped[int | None] = mapped_column(ForeignKey("establishments.id"), index=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    # Incrémenté à chaque changement de mot de passe : les anciens jetons deviennent invalides.
    token_version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    establishment: Mapped[Establishment | None] = relationship(lazy="selectin")
    managed: Mapped[list[Establishment]] = relationship(
        secondary=admin_establishments, lazy="selectin", order_by=Establishment.name)


class Ecue(Base):
    __tablename__ = "ecues"
    __table_args__ = (UniqueConstraint("establishment_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    establishment_id: Mapped[int] = mapped_column(ForeignKey("establishments.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    level: Mapped[str] = mapped_column(String(50), default="")
    semester: Mapped[str] = mapped_column(String(20), default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    establishment: Mapped[Establishment] = relationship(lazy="selectin")
    lessons: Mapped[list["Lesson"]] = relationship(lazy="selectin", back_populates="ecue", order_by="Lesson.position, Lesson.id")


class Lesson(Base):
    __tablename__ = "lessons"
    __table_args__ = (UniqueConstraint("ecue_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    ecue_id: Mapped[int] = mapped_column(ForeignKey("ecues.id"), index=True)
    code: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(default=1)
    is_active: Mapped[bool] = mapped_column(default=True)
    max_attempts: Mapped[int | None]  # None = illimité
    duration_minutes: Mapped[int | None]  # None = sans chrono général
    opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    question_count: Mapped[int | None]  # None = toutes les questions
    shuffle_questions: Mapped[bool] = mapped_column(default=True)
    shuffle_options: Mapped[bool] = mapped_column(default=True)
    show_explanations: Mapped[bool] = mapped_column(default=True)
    ecue: Mapped[Ecue] = relationship(lazy="selectin", back_populates="lessons")


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(20))
    statement: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSONB, default=list)
    correct_answers: Mapped[list] = mapped_column(JSONB)
    explanation: Mapped[str] = mapped_column(Text, default="")
    points: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=1)
    time_limit_seconds: Mapped[int | None]  # None = sans chronomètre
    is_active: Mapped[bool] = mapped_column(default=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Exam(Base):
    __tablename__ = "exams"
    id: Mapped[int] = mapped_column(primary_key=True)
    ecue_id: Mapped[int] = mapped_column(ForeignKey("ecues.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    duration_minutes: Mapped[int | None]  # None = sans chrono général
    opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_attempts: Mapped[int | None]
    shuffle_questions: Mapped[bool] = mapped_column(default=True)
    shuffle_options: Mapped[bool] = mapped_column(default=True)
    show_correction: Mapped[bool] = mapped_column(default=True)
    is_published: Mapped[bool] = mapped_column(default=False)
    ecue: Mapped[Ecue] = relationship(lazy="selectin")
    parts: Mapped[list["ExamLesson"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class ExamLesson(Base):
    __tablename__ = "exam_lessons"
    exam_id: Mapped[int] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"), primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), primary_key=True)
    question_count: Mapped[int]
    lesson: Mapped[Lesson] = relationship(lazy="selectin")


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (
        CheckConstraint("mode in ('training','exam')", name="ck_attempt_mode"),
        CheckConstraint("(lesson_id is null) <> (exam_id is null)", name="ck_attempt_target"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    mode: Mapped[str] = mapped_column(String(10))
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("lessons.id"), index=True)
    exam_id: Mapped[int | None] = mapped_column(ForeignKey("exams.id"), index=True)
    status: Mapped[str] = mapped_column(String(15), default="in_progress")
    show_correction: Mapped[bool] = mapped_column(default=True)
    show_explanations: Mapped[bool] = mapped_column(default=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    score: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    max_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    user: Mapped[User] = relationship(lazy="selectin")
    lesson: Mapped[Lesson | None] = relationship(lazy="selectin")
    exam: Mapped[Exam | None] = relationship(lazy="selectin")
    items: Mapped[list["AttemptQuestion"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="AttemptQuestion.position"
    )


class AttemptQuestion(Base):
    """Copie figée de la question au moment du tirage : l'historique ne change pas si on la corrige."""

    __tablename__ = "attempt_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    attempt_id: Mapped[int] = mapped_column(ForeignKey("attempts.id", ondelete="CASCADE"), index=True)
    question_id: Mapped[int | None] = mapped_column(ForeignKey("questions.id", ondelete="SET NULL"))
    position: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSONB)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answer: Mapped[list | None] = mapped_column(JSONB)
    is_correct: Mapped[bool | None]
    earned_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))


class AdminLog(Base):
    __tablename__ = "admin_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(80))
    details: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    user: Mapped[User] = relationship(lazy="selectin")


class ImportLog(Base):
    __tablename__ = "import_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("lessons.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(255))
    mode: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10))
    imported: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[int] = mapped_column(default=0)
    invalid: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
