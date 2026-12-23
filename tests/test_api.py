import json
from datetime import timedelta

from app.core.config import Settings
from app.database import SessionLocal
from app.models import Attempt, AttemptQuestion, utcnow

API = "/api/v1"
RIGHT = {"single_choice": ["B"], "true_false": [True], "short_answer": ["  booleen. "]}


def answers(attempt, values=RIGHT):
    return {"answers": [{"question_id": q["id"], "answer": values[q["type"]]} for q in attempt["questions"]]}


def start(client, world, who="alice"):
    return client.post(f"{API}/lessons/{world['lesson']['id']}/attempts", headers=world[who])


def test_training_grades_and_hides_answers_before_submit(client, world):
    attempt = start(client, world).json()
    assert "correct_answers" not in json.dumps(attempt) and "explanation" not in json.dumps(attempt)
    result = client.post(f"{API}/attempts/{attempt['id']}/submit", json=answers(attempt), headers=world["alice"]).json()
    assert (result["score"], result["max_score"], result["score_20"]) == (4, 4, 20)
    assert all(q["is_correct"] for q in result["questions"])
    again = client.post(f"{API}/attempts/{attempt['id']}/submit", json=answers(attempt), headers=world["alice"])
    assert again.status_code == 409


def test_attempt_limit_and_resume(client, world):
    first = start(client, world).json()
    assert start(client, world).json()["id"] == first["id"]
    for _ in range(2):
        attempt = start(client, world).json()
        client.post(f"{API}/attempts/{attempt['id']}/submit", json={"answers": []}, headers=world["alice"])
    assert start(client, world).status_code == 409


def test_isolation_between_establishments(client, world):
    attempt = start(client, world).json()
    bob = world["bob"]
    assert client.get(f"{API}/ecues", headers=bob).json() == []
    assert client.get(f"{API}/ecues/{world['ecue']['id']}", headers=bob).status_code == 404
    assert start(client, world, "bob").status_code == 404
    assert client.get(f"{API}/attempts/{attempt['id']}", headers=bob).status_code == 404
    assert client.get(f"{API}/admin/results", headers=bob).status_code == 403


def make_exam(client, admin, world, **extra):
    body = {"ecue_id": world["ecue"]["id"], "title": "Examen", "max_attempts": 1, "is_published": True,
            "parts": [{"lesson_id": world["lesson"]["id"], "question_count": 3}], **extra}
    return client.post(f"{API}/admin/exams", json=body, headers=admin)


def set_timer(client, admin, world, seconds=30):
    url = f"{API}/admin/lessons/{world['lesson']['id']}/questions"
    for q in client.get(url, headers=admin).json():
        body = {k: q[k] for k in ("type", "statement", "options", "correct_answers", "explanation", "points")}
        response = client.patch(f"{API}/admin/questions/{q['id']}", headers=admin,
                                json={**body, "time_limit_seconds": seconds})
        assert response.status_code == 200, response.text


def age(client, item_id, seconds):
    async def run():
        async with SessionLocal() as db:
            item = await db.get(AttemptQuestion, item_id)
            item.opened_at -= timedelta(seconds=seconds)
            await db.commit()

    client.portal.call(run)


def test_question_timer_is_enforced_by_server(client, admin, world):
    set_timer(client, admin, world)
    exam = make_exam(client, admin, world).json()
    alice = world["alice"]
    attempt = client.post(f"{API}/exams/{exam['id']}/attempts", headers=alice).json()
    assert all(q["locked"] and "statement" not in q and "options" not in q for q in attempt["questions"])
    url = f"{API}/attempts/{attempt['id']}"
    # Répondre sans avoir ouvert la question n'a aucun effet.
    client.put(f"{url}/answers", json=answers(attempt), headers=alice)
    first, second, third = [client.post(f"{url}/questions/{q['id']}/open", headers=alice).json()
                            for q in attempt["questions"]]
    assert 28 <= first["remaining_seconds"] <= 30 and first["statement"] and first["answer"] is None
    age(client, second["id"], 60)
    again = client.post(f"{url}/questions/{second['id']}/open", headers=alice).json()
    assert again["remaining_seconds"] == 0  # rouvrir ne relance pas le chrono
    result = client.post(f"{url}/submit", json=answers({"questions": [first, second, third]}), headers=alice).json()
    assert [q["is_correct"] for q in result["questions"]] == [True, False, True]


def test_global_timer_for_training_and_exam(client, admin, world):
    lesson = world["lesson"]
    body = {"ecue_id": world["ecue"]["id"], "code": lesson["code"], "title": lesson["title"], "duration_minutes": 10}
    assert client.patch(f"{API}/admin/lessons/{lesson['id']}", json=body, headers=admin).status_code == 200
    exam = make_exam(client, admin, world, duration_minutes=5).json()
    alice = world["alice"]
    for path, seconds in ((f"lessons/{lesson['id']}", 600), (f"exams/{exam['id']}", 300)):
        attempt = client.post(f"{API}/{path}/attempts", headers=alice).json()
        assert seconds - 5 <= attempt["remaining_seconds"] <= seconds

        async def expire():
            async with SessionLocal() as db:
                row = await db.get(Attempt, attempt["id"])
                row.deadline_at = utcnow() - timedelta(minutes=1)
                await db.commit()

        client.portal.call(expire)
        result = client.post(f"{API}/attempts/{attempt['id']}/submit", json=answers(attempt), headers=alice).json()
        assert result["status"] == "expired" and result["score"] == 0


def test_opening_and_closing_window(client, admin, world):
    alice = world["alice"]
    now = utcnow()
    at = lambda **delta: (now + timedelta(**delta)).isoformat()
    assert make_exam(client, admin, world, opens_at=at(hours=2), closes_at=at(hours=1)).status_code == 422
    for window in ({"opens_at": at(hours=1)}, {"closes_at": at(hours=-1)}):
        exam = make_exam(client, admin, world, **window).json()
        assert client.post(f"{API}/exams/{exam['id']}/attempts", headers=alice).status_code == 409
    # La fermeture raccourcit le chrono général.
    exam = make_exam(client, admin, world, duration_minutes=60, closes_at=at(minutes=5)).json()
    attempt = client.post(f"{API}/exams/{exam['id']}/attempts", headers=alice).json()
    assert 290 <= attempt["remaining_seconds"] <= 300
    lesson = world["lesson"]
    body = {"ecue_id": world["ecue"]["id"], "code": lesson["code"], "title": lesson["title"], "opens_at": at(hours=1)}
    assert client.patch(f"{API}/admin/lessons/{lesson['id']}", json=body, headers=admin).status_code == 200
    assert start(client, world).status_code == 409


def test_exam_can_hide_correction(client, admin, world):
    exam = make_exam(client, admin, world, show_correction=False).json()
    attempt = client.post(f"{API}/exams/{exam['id']}/attempts", headers=world["alice"]).json()
    result = client.post(f"{API}/attempts/{attempt['id']}/submit", json=answers(attempt), headers=world["alice"]).json()
    assert result["score"] == 4 and result["questions"] == []
    assert client.get(f"{API}/admin/attempts/{attempt['id']}", headers=admin).json()["questions"]


def test_exam_rejects_more_questions_than_available(client, admin, world):
    response = make_exam(client, admin, world, parts=[{"lesson_id": world["lesson"]["id"], "question_count": 9}])
    assert response.status_code == 422


def make_admin(client, headers, email, schools, role="admin"):
    return client.post(f"{API}/admin/admins", headers=headers, json={
        "full_name": "Admin " + email, "email": email, "password": "motdepasse-second",
        "role": role, "establishment_ids": schools})


def login_as(client, email):
    response = client.post(f"{API}/auth/login", json={"email": email, "password": "motdepasse-second"})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_admin_roles(client, admin, world):
    a, b = world["a"]["id"], world["b"]["id"]
    assert make_admin(client, world["alice"], "x@ana.ci", [a]).status_code == 403
    assert make_admin(client, admin, "boss@ana.ci", [a], "school_admin").status_code == 201
    assert make_admin(client, admin, "both@ana.ci", [a, b]).status_code == 201
    boss = login_as(client, "boss@ana.ci")
    assert make_admin(client, boss, "n@ana.ci", [b]).status_code == 403
    assert make_admin(client, boss, "n@ana.ci", [a, b]).status_code == 403
    assert make_admin(client, boss, "n@ana.ci", [a], "school_admin").status_code == 403
    ident = make_admin(client, boss, "n@ana.ci", [a]).json()["id"]
    # L'admin rattaché aussi à B échappe au super admin de A.
    listed = client.get(f"{API}/admin/admins", headers=boss).json()
    assert [u["email"] for u in listed] == ["n@ana.ci"]
    both = next(u for u in client.get(f"{API}/admin/admins", headers=admin).json() if u["email"] == "both@ana.ci")
    assert client.post(f"{API}/admin/admins/{both['id']}/reset-password", headers=boss).status_code == 404
    simple = login_as(client, "n@ana.ci")
    assert client.get(f"{API}/admin/admins", headers=simple).status_code == 403
    client.post(f"{API}/admin/admins/{ident}/toggle", headers=boss)
    assert client.get(f"{API}/admin/dashboard", headers=simple).status_code == 401


def test_admin_cannot_reach_another_establishment(client, admin, world):
    """Toutes les routes qui visent des données de l'établissement A, appelées par un admin de B."""
    lesson = world["lesson"]["id"]
    ecue = world["ecue"]["id"]
    a = world["a"]["id"]
    exam = make_exam(client, admin, world).json()["id"]
    attempt = start(client, world).json()["id"]
    alice = client.get(f"{API}/admin/students?search=alice", headers=admin).json()[0]["id"]
    question = client.get(f"{API}/admin/lessons/{lesson}/questions", headers=admin).json()[0]["id"]
    assert make_admin(client, admin, "b@ana.ci", [world["b"]["id"]], "school_admin").status_code == 201
    other = login_as(client, "b@ana.ci")

    bodies = {
        "ecue": {"establishment_id": a, "code": "X", "title": "X"},
        "lesson": {"ecue_id": ecue, "code": "X", "title": "X"},
        "exam": {"ecue_id": ecue, "title": "X", "parts": [{"lesson_id": lesson, "question_count": 1}]},
        "question": {"type": "true_false", "statement": "?", "correct_answers": [True]},
    }
    calls = [
        ("post", "ecues", bodies["ecue"]), ("patch", f"ecues/{ecue}", bodies["ecue"]), ("delete", f"ecues/{ecue}", None),
        ("post", "lessons", bodies["lesson"]), ("patch", f"lessons/{lesson}", bodies["lesson"]),
        ("delete", f"lessons/{lesson}", None), ("get", f"lessons/{lesson}/questions", None),
        ("post", f"lessons/{lesson}/questions", bodies["question"]), ("get", f"lessons/{lesson}/export", None),
        ("patch", f"questions/{question}", bodies["question"]), ("delete", f"questions/{question}", None),
        ("post", "exams", bodies["exam"]), ("patch", f"exams/{exam}", bodies["exam"]), ("delete", f"exams/{exam}", None),
        ("post", f"students/{alice}/toggle", None), ("post", f"students/{alice}/reset-password", None),
        ("get", f"attempts/{attempt}", None), ("delete", f"attempts/{attempt}", None),
    ]
    for method, path, body in calls:
        response = client.request(method, f"{API}/admin/{path}", headers=other, json=body)
        assert response.status_code == 404, (method, path, response.status_code)
    for step in ("preview", "confirm"):
        assert upload(client, other, world, bank(NEW), step).status_code == 404
    for path in ("ecues", "lessons", f"lessons?ecue_id={ecue}", "exams",
                 "results", f"results?establishment_id={a}"):
        assert client.get(f"{API}/admin/{path}", headers=other).json() == [], path
    assert [u["email"] for u in client.get(f"{API}/admin/students", headers=other).json()] == ["bob@ub.ci"]
    assert "alice" not in client.get(f"{API}/admin/results.csv", headers=other).text
    assert [e["code"] for e in client.get(f"{API}/admin/establishments", headers=other).json()] == ["UB"]
    assert client.get(f"{API}/admin/dashboard", headers=other).json()["students"] == 1
    assert client.get(f"{API}/admin/logs", headers=other).json() == {"actions": [], "imports": []}
    body = {"code": "UB", "name": "Autre"}
    assert client.patch(f"{API}/admin/establishments/{world['b']['id']}", json=body, headers=other).status_code == 403


def test_database_url_is_converted():
    url = Settings(database_url="postgresql+psycopg://u:p@h:1/d?sslmode=require").database_url
    assert url == "postgresql+asyncpg://u:p@h:1/d?ssl=require"


def upload(client, admin, world, data, step="confirm", mode="append"):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return client.post(f"{API}/admin/imports/{step}", headers=admin, files={"file": ("q.json", raw)},
                       data={"lesson_id": world["lesson"]["id"], "mode": mode})


def bank(*questions):
    return {"ecue_code": "INF101", "lesson_code": "L1", "questions": list(questions)}


NEW = {"type": "true_false", "statement": "Nouveau ?", "correct_answers": [False]}
BAD = {"type": "single_choice", "statement": "Mauvais", "options": [], "correct_answers": ["Z"]}


def total(client, admin, world):
    return len(client.get(f"{API}/admin/lessons/{world['lesson']['id']}/questions", headers=admin).json())


def test_import_is_all_or_nothing(client, admin, world):
    preview = upload(client, admin, world, bank(NEW, BAD), "preview").json()
    assert preview["valid_count"] == 1 and preview["invalid"][0]["number"] == 2
    assert upload(client, admin, world, bank(NEW, BAD)).status_code == 422
    assert total(client, admin, world) == 3
    assert upload(client, admin, world, bank(NEW, NEW)).json() == {"imported": 1, "skipped": 1}
    assert upload(client, admin, world, bank(NEW)).status_code == 422
    assert total(client, admin, world) == 4
    logs = client.get(f"{API}/admin/logs", headers=admin).json()["imports"]
    assert [x["status"] for x in logs] == ["rejected", "success", "rejected"]


def test_import_rejects_malformed_files(client, admin, world):
    for data in (b"{", b"\xff\xfe\x00", b"[" * 100000, [], bank(), {**bank(NEW), "lesson_code": "AUTRE"}):
        assert upload(client, admin, world, data).status_code == 422
    assert upload(client, admin, world, bank({**NEW, "points": float("nan")})).status_code == 422
    assert total(client, admin, world) == 3


def test_replace_keeps_history(client, admin, world):
    attempt = start(client, world).json()
    client.post(f"{API}/attempts/{attempt['id']}/submit", json=answers(attempt), headers=world["alice"])
    assert upload(client, admin, world, bank(NEW), mode="replace").status_code == 200
    assert total(client, admin, world) == 1
    old = client.get(f"{API}/attempts/{attempt['id']}", headers=world["alice"]).json()
    assert old["score"] == 4 and len(old["questions"]) == 3


def test_reset_password_and_deactivation(client, admin, world):
    student = client.get(f"{API}/admin/students?search=alice", headers=admin).json()[0]
    temporary = client.post(f"{API}/admin/students/{student['id']}/reset-password", headers=admin).json()
    assert client.get(f"{API}/auth/me", headers=world["alice"]).status_code == 401
    login = {"email": "ALICE@ua.ci", "password": temporary["temporary_password"]}
    assert client.post(f"{API}/auth/login", json=login).status_code == 200
    client.post(f"{API}/admin/students/{student['id']}/toggle", headers=admin)
    assert client.post(f"{API}/auth/login", json=login).status_code == 401


def test_login_throttle_and_dependencies(client, admin, world):
    for _ in range(5):
        client.post(f"{API}/auth/login", json={"email": "admin@ana.ci", "password": "x"})
    assert client.post(f"{API}/auth/login", json={"email": "admin@ana.ci", "password": "x"}).status_code == 429
    assert client.delete(f"{API}/admin/ecues/{world['ecue']['id']}", headers=admin).status_code == 409
    assert client.delete(f"{API}/admin/establishments/{world['a']['id']}", headers=admin).status_code == 409


def test_csv_neutralises_formulas(client, admin, world):
    client.post(f"{API}/auth/register", json={"full_name": "=1+1", "email": "f@ua.ci", "password": "motdepasse",
                                               "establishment_id": world["a"]["id"]})
    token = client.post(f"{API}/auth/login", json={"email": "f@ua.ci", "password": "motdepasse"}).json()["access_token"]
    client.post(f"{API}/lessons/{world['lesson']['id']}/attempts", headers={"Authorization": f"Bearer {token}"})
    assert "'=1+1" in client.get(f"{API}/admin/results.csv", headers=admin).text
