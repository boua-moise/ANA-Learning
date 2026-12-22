from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://ana:ana@localhost:5432/ana_learning"
    secret_key: str = ""
    access_token_minutes: int = 480
    max_import_bytes: int = 2_000_000
    max_import_questions: int = 1000
    exam_grace_seconds: int = 10
    @field_validator("database_url")
    @classmethod
    def use_psycopg(cls, url: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if len(settings.secret_key) < 32:
        raise RuntimeError(
            "SECRET_KEY manquante ou trop courte (32 caractères minimum). Voir .env.example."
        )
    return settings
