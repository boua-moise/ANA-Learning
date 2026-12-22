import os

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://ana:ana@localhost:5432/ana_test")
os.environ["SECRET_KEY"] = "cle-de-test-uniquement-ne-pas-utiliser-en-production"

import pytest
from fastapi.testclient import TestClient

from app.core.security import hash_password, throttle
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import User


@pytest.fixture(autouse=True)
def fresh_database():
    # Les tests effacent tout : refuser toute base dont le nom ne finit pas par _test.
    assert engine.url.database.endswith("_test"), "Base de test attendue (…_test)"
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    throttle.failures.clear()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def bearer(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def admin(client):
    with SessionLocal() as db:
        db.add(User(full_name="Admin", email="admin@ana.ci", role="super_admin",
                    password_hash=hash_password("motdepasse-admin")))
        db.commit()
    return bearer(client.post("/api/v1/auth/login",
                              json={"email": "admin@ana.ci", "password": "motdepasse-admin"}))


@pytest.fixture
def world(client, admin):
    """Deux universités, un ECUE et une leçon de 3 questions dans la première."""
    post = lambda url, body: client.post(f"/api/v1{url}", json=body, headers=admin).json()
    a = post("/admin/establishments", {"code": "UA", "name": "Université A"})
    b = post("/admin/establishments", {"code": "UB", "name": "Université B"})
    ecue = post("/admin/ecues", {"establishment_id": a["id"], "code": "INF101", "title": "Algorithmique"})
    lesson = post("/admin/lessons", {"ecue_id": ecue["id"], "code": "L1", "title": "Introduction",
                                     "max_attempts": 2})
    questions = [
        {"type": "single_choice", "statement": "Un ?", "options": [{"id": "A", "text": "a"}, {"id": "B", "text": "b"}],
         "correct_answers": ["B"], "explanation": "car"},
        {"type": "true_false", "statement": "Vrai ?", "correct_answers": [True]},
        {"type": "short_answer", "statement": "Mot ?", "correct_answers": ["Booléen"], "points": 2},
    ]
    for q in questions:
        assert client.post(f"/api/v1/admin/lessons/{lesson['id']}/questions", json=q, headers=admin).status_code == 201

    def student(email, school):
        return bearer(client.post("/api/v1/auth/register", json={
            "full_name": "Étudiant " + email, "email": email, "password": "motdepasse",
            "establishment_id": school}))

    return {"a": a, "b": b, "ecue": ecue, "lesson": lesson,
            "alice": student("alice@ua.ci", a["id"]), "bob": student("bob@ub.ci", b["id"])}
