import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Lesson, Question
from app.services.questions import validate_question


class ImportRejected(ValueError):
    pass


async def analyse(db: AsyncSession, lesson: Lesson, payload: bytes, mode: str) -> dict:
    """Analyse un fichier sans rien écrire. mode : append (ajouter) ou replace (remplacer)."""
    settings = get_settings()
    if len(payload) > settings.max_import_bytes:
        raise ImportRejected("Fichier trop volumineux.")
    try:
        data = json.loads(payload.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise ImportRejected("Le fichier doit être encodé en UTF-8.")
    except json.JSONDecodeError as exc:
        raise ImportRejected(f"JSON invalide, ligne {exc.lineno}, colonne {exc.colno} : {exc.msg}")
    except (RecursionError, ValueError):
        raise ImportRejected("JSON illisible.")
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list) or not data["questions"]:
        raise ImportRejected("Le fichier doit contenir une liste « questions » non vide.")
    for key, expected in (("ecue_code", lesson.ecue.code), ("lesson_code", lesson.code)):
        if data.get(key) != expected:
            raise ImportRejected(f"« {key} » doit valoir « {expected} » pour la leçon sélectionnée.")
    if len(data["questions"]) > settings.max_import_questions:
        raise ImportRejected(f"Maximum {settings.max_import_questions} questions par fichier.")

    seen: set[str] = set()
    if mode == "append":
        seen = set(await db.scalars(select(Question.fingerprint).where(Question.lesson_id == lesson.id)))
    valid, invalid, duplicates = [], [], []
    for number, raw in enumerate(data["questions"], start=1):
        question, errors = validate_question(raw)
        if errors:
            invalid.append({"number": number, "errors": errors})
        elif question["fingerprint"] in seen:
            duplicates.append({"number": number, "statement": question["statement"]})
        else:
            seen.add(question["fingerprint"])
            valid.append(question)
    return {"valid": valid, "invalid": invalid, "duplicates": duplicates}
