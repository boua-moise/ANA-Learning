import json
from datetime import timedelta

from app.database import SessionLocal
from app.models import Attempt, utcnow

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
    body = {"ecue_id": world["ecue"]["id"], "title": "Examen", "duration_minutes": 10, "max_attempts": 1,
            "is_published": True, "parts": [{"lesson_id": world["lesson"]["id"], "question_count": 3}], **extra}
    return client.post(f"{API}/admin/exams", json=body, headers=admin)


def expire(attempt_id):
    with SessionLocal() as db:
        db.get(Attempt, attempt_id).deadline_at = utcnow() - timedelta(minutes=1)
        db.commit()


def test_exam_deadline_enforced_by_server(client, admin, world):
    exam = make_exam(client, admin, world).json()
    attempt = client.post(f"{API}/exams/{exam['id']}/attempts", headers=world["alice"]).json()
    assert 590 <= attempt["remaining_seconds"] <= 600
    expire(attempt["id"])
    result = client.post(f"{API}/attempts/{attempt['id']}/submit", json=answers(attempt), headers=world["alice"]).json()
    assert result["status"] == "expired" and result["score"] == 0
    assert client.post(f"{API}/exams/{exam['id']}/attempts", headers=world["alice"]).status_code == 409


def test_exam_keeps_saved_answers_and_can_hide_correction(client, admin, world):
    exam = make_exam(client, admin, world, show_correction=False).json()
    attempt = client.post(f"{API}/exams/{exam['id']}/attempts", headers=world["alice"]).json()
    url = f"{API}/attempts/{attempt['id']}"
    assert client.put(f"{url}/answers", json=answers(attempt), headers=world["alice"]).status_code == 200
    expire(attempt["id"])
    result = client.get(url, headers=world["alice"]).json()
    assert result["score"] == 4 and result["questions"] == []
    assert client.get(f"{API}/admin/attempts/{attempt['id']}", headers=admin).json()["questions"]


def test_exam_rejects_more_questions_than_available(client, admin, world):
    response = make_exam(client, admin, world, parts=[{"lesson_id": world["lesson"]["id"], "question_count": 9}])
    assert response.status_code == 422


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
