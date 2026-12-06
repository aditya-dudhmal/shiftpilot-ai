"""API integration tests against a throwaway SQLite database."""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
tmp.close()
os.environ["DATABASE_URL"] = f"sqlite:///{tmp.name}"

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_employees  # noqa: E402

Base.metadata.create_all(bind=engine)
# TestClient without a context manager does not run lifespan/startup,
# so seed explicitly here (the same call the app runs on startup).
seed_employees(SessionLocal())
client = TestClient(app)


def test_health():
    assert client.get("/health").json()["status"] == "ok"


def test_employees_seeded_and_crud():
    r = client.get("/api/employees")
    assert r.status_code == 200 and len(r.json()) >= 20
    created = client.post("/api/employees", json={
        "name": "Test Person", "role": "Server", "max_hours_per_week": 12,
        "availability": {"Monday": ["Morning"]}}).json()
    assert created["name"] == "Test Person"
    assert client.get(f"/api/employees/{created['id']}").status_code == 200
    assert client.put(f"/api/employees/{created['id']}",
                      json={"max_hours_per_week": 16}).json()["max_hours_per_week"] == 16
    assert client.delete(f"/api/employees/{created['id']}").status_code == 204
    assert client.get(f"/api/employees/{created['id']}").status_code == 404


def test_employee_validation_rejects_bad_role():
    assert client.post("/api/employees", json={
        "name": "Bad Role", "role": "Wizard", "max_hours_per_week": 20}).status_code == 422


def test_generate_and_schedule_and_export():
    gen = client.post("/api/schedules/generate", json={})
    assert gen.status_code == 200
    assert gen.json()["coverage"] >= 0.5
    sched = client.get("/api/schedules").json()
    assert len(sched["assignments"]) > 0
    assert "analytics" in sched and "conflicts" in sched
    csv = client.get("/api/export/csv")
    assert csv.status_code == 200 and "Alex Morgan" in csv.text or "week_start" in csv.text
    xlsx = client.get("/api/export/excel")
    assert xlsx.status_code == 200 and len(xlsx.content) > 1000


def test_assistant_parse_and_apply():
    r = client.post("/api/assistant/parse", json={"text": "Give Maya fewer evening shifts next week"})
    assert r.status_code == 200 and r.json()["ok"] is True
    bad = client.post("/api/assistant/parse", json={"text": "Give Zebra fewer evening shifts"})
    assert bad.json()["ok"] is False
    cons = client.get("/api/constraints").json()
    assert any(c["employee_name"] == "Maya Patel" for c in cons)


@pytest.mark.parametrize("payload", [
    {"role": "Wizard"}, {"name": "  "}, {"availability": {"Funday": ["Morning"]}},
    {"availability": {"Monday": ["Noon"]}}, {"name": None}, {"max_hours_per_week": None},
])
def test_update_rejects_invalid_fields(payload):
    employee = client.get("/api/employees").json()[0]
    url = f"/api/employees/{employee['id']}"
    assert client.put(url, json=payload).status_code == 422
    assert client.get(url).json() == employee


def test_names_are_trimmed_and_case_insensitively_unique():
    assert client.post("/api/employees", json={"name": " alex morgan ", "role": "Cook"}).status_code == 409


def test_infeasible_rules_preserve_schedule_and_can_be_removed():
    week = "2027-01-04"
    req = {"week_start": week}
    assert client.post("/api/schedules/generate", json=req).status_code == 200
    url = f"/api/schedules?week_start={week}"
    before = client.get(url).json()["assignments"]
    assert before
    assert client.post("/api/schedules/generate", json={**req, "replace": False}).status_code == 409
    for text in ("Cap Jordan at 8 hours", "Jordan needs at least 16 hours"):
        result = client.post("/api/assistant/parse", json={**req, "text": text})
        assert result.json()["ok"] is True, result.json()
    result = client.post("/api/schedules/generate", json=req)
    assert result.status_code == 409
    assert client.get(url).json()["assignments"] == before
    rules = client.get(f"/api/constraints?week_start={week}").json()
    cap = next(c for c in rules if c["kind"] == "max_hours")
    assert client.delete(f"/api/constraints/{cap['id']}").status_code == 204
    assert client.post("/api/schedules/generate", json=req).status_code == 200


def test_roster_changes_keep_saved_rules_and_shifts_consistent():
    week = "2027-02-01"
    created = client.post("/api/employees", json={
        "name": "Regression Cook", "role": "Cook", "max_hours_per_week": 12,
        "availability": {"Monday": ["Morning"], "Tuesday": ["Morning"]},
    }).json()
    url = f"/api/employees/{created['id']}"
    shifts_url = f"/api/schedules?week_start={week}"
    rules_url = f"/api/constraints?week_start={week}"
    rule = client.post("/api/assistant/parse", json={
        "week_start": week, "text": "Regression Cook needs at least 8 hours",
    }).json()
    assert rule["ok"] is True, rule
    assert client.post("/api/schedules/generate", json={"week_start": week}).status_code == 200
    assert client.put(url, json={"name": " Renamed Cook "}).json()["name"] == "Renamed Cook"
    assert any(x["employee_name"] == "Renamed Cook" for x in client.get(shifts_url).json()["assignments"])
    assert client.get(rules_url).json()[0]["employee_name"] == "Renamed Cook"
    assert client.delete(url).status_code == 204
    assert all(x["employee_name"] != "Renamed Cook" for x in client.get(shifts_url).json()["assignments"])
    assert client.get(rules_url).json() == []


def test_week_must_be_iso_monday():
    assert client.get("/api/export/csv", params={"week_start": "2027-01-05"}).status_code == 422
    assert client.post("/api/schedules/generate", json={"week_start": "not-a-date"}).status_code == 422
