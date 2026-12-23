from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Register(Input):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    establishment_id: int

    @field_validator("email")
    @classmethod
    def lower(cls, v: str) -> str:
        return v.lower()


class Login(Input):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class PasswordChange(Input):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class AdminScope(Input):
    role: Literal["admin", "school_admin"] = "admin"
    establishment_ids: list[int] = Field(min_length=1, max_length=200)


class AdminIn(AdminScope):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def lower(cls, v: str) -> str:
        return v.lower()


class EstablishmentIn(Input):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=2, max_length=200)
    is_active: bool = True


class EcueIn(Input):
    establishment_id: int
    code: str = Field(min_length=1, max_length=30)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    level: str = Field(default="", max_length=50)
    semester: str = Field(default="", max_length=20)
    is_active: bool = True


class Window(Input):
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.opens_at and self.closes_at and self.closes_at <= self.opens_at:
            raise ValueError("La fermeture doit être postérieure à l'ouverture.")
        return self


class LessonIn(Window):
    ecue_id: int
    code: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    position: int = Field(default=1, ge=1, le=1000)
    is_active: bool = True
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    max_attempts: int | None = Field(default=None, ge=1, le=1000)
    question_count: int | None = Field(default=None, ge=1, le=500)
    shuffle_questions: bool = True
    shuffle_options: bool = True
    show_explanations: bool = True


class ExamPartIn(Input):
    lesson_id: int
    question_count: int = Field(ge=1, le=500)


class ExamIn(Window):
    ecue_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    max_attempts: int | None = Field(default=None, ge=1, le=1000)
    shuffle_questions: bool = True
    shuffle_options: bool = True
    show_correction: bool = True
    is_published: bool = False
    parts: list[ExamPartIn] = Field(min_length=1, max_length=100)


class QuestionIn(Input):
    type: Literal["single_choice", "multiple_choice", "true_false", "short_answer"]
    statement: str
    options: list[dict] = []
    correct_answers: list
    explanation: str = ""
    points: float = 1
    time_limit_seconds: int | None = None
    is_active: bool = True


class AnswerIn(Input):
    question_id: int  # identifiant de la ligne dans la tentative
    answer: list[str | bool] = Field(max_length=20)


class AnswersIn(Input):
    answers: list[AnswerIn] = Field(max_length=500)
