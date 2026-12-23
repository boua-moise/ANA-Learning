"""Validation et correction des questions. Aucune donnée importée n'est exécutée."""
import hashlib
import math
import unicodedata
from decimal import Decimal

TYPES = ("single_choice", "multiple_choice", "true_false", "short_answer")
ALLOWED_KEYS = {"type", "statement", "options", "correct_answers", "explanation", "points", "is_active", "time_limit_seconds"}


def normalize(text: str) -> str:
    """Ignore casse, accents, espaces répétés et ponctuation finale."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c)).replace("’", "'")
    return " ".join(plain.split()).rstrip(" .!?;:")


def fingerprint(kind: str, statement: str) -> str:
    return hashlib.sha256(f"{kind}|{normalize(statement)}".encode()).hexdigest()


def _text(value, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and "\x00" not in value


def validate_question(raw) -> tuple[dict | None, list[str]]:
    if not isinstance(raw, dict):
        return None, ["La question doit être un objet JSON."]
    errors: list[str] = []
    unknown = set(raw) - ALLOWED_KEYS
    if unknown:
        errors.append(f"Champs inconnus : {', '.join(sorted(unknown))}.")
    kind = raw.get("type")
    if kind not in TYPES:
        return None, errors + [f"Type invalide. Types acceptés : {', '.join(TYPES)}."]
    if not _text(raw.get("statement"), 5000):
        errors.append("Énoncé (statement) manquant ou trop long.")
    explanation = raw.get("explanation", "")
    if not isinstance(explanation, str) or len(explanation) > 5000 or "\x00" in explanation:
        errors.append("Explication (explanation) invalide.")
    points = raw.get("points", 1)
    if isinstance(points, bool) or not isinstance(points, (int, float)) or not math.isfinite(points) \
            or not 0.01 <= points <= 100:
        errors.append("points doit être un nombre entre 0,01 et 100.")
    limit = raw.get("time_limit_seconds")
    if limit is not None and (type(limit) is not int or not 5 <= limit <= 3600):
        errors.append("time_limit_seconds doit être un entier entre 5 et 3600, ou absent.")
    if not isinstance(raw.get("is_active", True), bool):
        errors.append("is_active doit valoir true ou false.")

    correct = raw.get("correct_answers")
    options = raw.get("options") or []
    if not isinstance(correct, list) or not correct:
        return None, errors + ["correct_answers doit être une liste non vide."]

    clean_options: list[dict] = []
    if kind in ("single_choice", "multiple_choice"):
        ids: list[str] = []
        if not isinstance(options, list) or not 2 <= len(options) <= 10:
            errors.append("Un QCM exige entre 2 et 10 propositions (options).")
        else:
            for option in options:
                if not (isinstance(option, dict) and _text(option.get("id"), 20) and _text(option.get("text"), 1000)):
                    errors.append("Chaque proposition exige un id et un text non vides.")
                    break
                ids.append(option["id"].strip())
                clean_options.append({"id": option["id"].strip(), "text": option["text"].strip()})
            if len(set(ids)) != len(ids):
                errors.append("Les identifiants des propositions doivent être uniques.")
        if not all(isinstance(c, str) for c in correct):
            errors.append("Les réponses d'un QCM sont des identifiants de propositions.")
        else:
            correct = [c.strip() for c in correct]
            if len(set(correct)) != len(correct) or any(c not in ids for c in correct):
                errors.append("Une bonne réponse est répétée ou ne correspond à aucune proposition.")
            if kind == "single_choice" and len(correct) != 1:
                errors.append("single_choice exige exactement une bonne réponse.")
    elif options:
        errors.append(f"{kind} n'accepte pas de propositions (options).")

    if kind == "true_false" and not (len(correct) == 1 and isinstance(correct[0], bool)):
        errors.append("true_false exige correct_answers: [true] ou [false].")
    if kind == "short_answer":
        if len(correct) > 20 or not all(_text(c, 300) and normalize(c) for c in correct):
            errors.append("short_answer exige de 1 à 20 réponses textuelles acceptées.")
        else:
            correct = [c.strip() for c in correct]

    if errors:
        return None, errors
    statement = raw["statement"].strip()
    return {
        "type": kind,
        "statement": statement,
        "options": clean_options,
        "correct_answers": correct,
        "explanation": explanation.strip(),
        "points": Decimal(str(points)).quantize(Decimal("0.01")),
        "time_limit_seconds": limit,
        "is_active": raw.get("is_active", True),
        "fingerprint": fingerprint(kind, statement),
    }, []


def is_correct(snapshot: dict, answer: list | None) -> bool:
    """Correction « tout ou rien »."""
    if not answer:
        return False
    kind, expected = snapshot["type"], snapshot["correct_answers"]
    if kind == "true_false":
        return len(answer) == 1 and isinstance(answer[0], bool) and answer[0] == expected[0]
    if not all(isinstance(a, str) for a in answer):
        return False
    if kind == "short_answer":
        return len(answer) == 1 and normalize(answer[0]) in {normalize(e) for e in expected}
    return len(answer) == len(set(answer)) and set(answer) == set(expected)
