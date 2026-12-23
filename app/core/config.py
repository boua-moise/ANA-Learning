import re
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://ana:ana@localhost:5432/ana_learning"
    secret_key: str = ""
    access_token_minutes: int = 480
    max_import_bytes: int = 2_000_000
    max_import_questions: int = 1000
    answer_grace_seconds: int = 3

    @field_validator("database_url")
    @classmethod
    def use_asyncpg(cls, url: str) -> str:
        scheme, sep, rest = url.partition("://")
        if scheme.split("+")[0] in ("postgres", "postgresql"):
            # asyncpg attend « ssl= » là où les adresses Aiven écrivent « sslmode= ».
            rest = re.sub(r"([?&])sslmode=", r"\1ssl=", rest)
            return "postgresql+asyncpg" + sep + rest
        return url


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if len(settings.secret_key) < 32:
        raise RuntimeError(
            "SECRET_KEY manquante ou trop courte (32 caractères minimum). Voir .env.example."
        )
    return settings
