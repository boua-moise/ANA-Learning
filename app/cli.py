"""Commandes : python -m app.cli create-admin | seed-demo"""
import asyncio
import getpass
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.security import hash_password
from app.database import SessionLocal, engine
from app.models import Ecue, Establishment, Exam, ExamLesson, Lesson, Question, User
from app.services.questions import validate_question


async def create_admin() -> None:
    email = (os.environ.get("ADMIN_EMAIL") or input("E-mail administrateur : ")).strip().lower()
    name = (os.environ.get("ADMIN_NAME") or input("Nom complet : ")).strip()
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Mot de passe (10 caractères min.) : ")
    if "@" not in email or not name or len(password) < 10:
        sys.exit("E-mail, nom ou mot de passe invalide (10 caractères minimum).")
    async with SessionLocal() as db:
        if await db.scalar(select(User).where(User.email == email)):
            sys.exit("Ce compte existe déjà.")
        db.add(User(full_name=name, email=email, role="super_admin", password_hash=hash_password(password)))
        await db.commit()
    print("Super-administrateur créé.")


async def ensure_admin() -> None:
    """Crée l'administrateur au démarrage s'il n'existe pas encore."""
    values = [os.environ.get(k) for k in ("ADMIN_EMAIL", "ADMIN_NAME", "ADMIN_PASSWORD")]
    if not all(values):
        return
    email = values[0].strip().lower()
    async with SessionLocal() as db:
        if await db.scalar(select(User).where(User.email == email)):
            return
    await create_admin()


async def seed_demo() -> None:
    examples = Path(__file__).resolve().parent.parent / "examples"
    async with SessionLocal() as db:
        if await db.scalar(select(Establishment).where(Establishment.code == "DEMO")):
            sys.exit("Les données de démonstration existent déjà.")
        school = Establishment(code="DEMO", name="Université de démonstration")
        ecue = Ecue(establishment=school, code="INF101", title="Algorithmique et programmation",
                    description="Fondamentaux de l'algorithmique.", level="Licence 1", semester="S1")
        lessons = []
        for position, path in enumerate(sorted(examples.glob("INF101-*.json")), start=1):
            data = json.loads(path.read_text(encoding="utf-8"))
            lesson = Lesson(ecue=ecue, code=data["lesson_code"], title=data["title"], position=position)
            db.add(lesson)
            await db.flush()
            for raw in data["questions"]:
                question, errors = validate_question(raw)
                if errors:
                    sys.exit(f"{path.name} : {errors}")
                db.add(Question(lesson_id=lesson.id, **question))
            lessons.append(lesson)
        exam = Exam(ecue=ecue, title="Examen blanc INF101", description="Questions des deux leçons.",
                    max_attempts=2, is_published=True)
        exam.parts = [ExamLesson(lesson_id=lesson.id, question_count=3) for lesson in lessons]
        db.add(exam)
        await db.commit()
    print("Démonstration créée : établissement, INF101, 2 leçons et 1 examen.")


if __name__ == "__main__":
    commands = {"create-admin": create_admin, "seed-demo": seed_demo, "ensure-admin": ensure_admin}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)

    async def main() -> None:
        try:
            await commands[sys.argv[1]]()
        finally:
            await engine.dispose()

    asyncio.run(main())
