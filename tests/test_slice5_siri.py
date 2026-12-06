from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import database as db_module
from app import main as main_module
from app.config import settings
from app.models import ScheduledBlock, Task
from app.routers import siri as siri_router
from app.seed import seed_defaults


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite database for Siri API tests."""
    db_file = tmp_path / "test_slice5.db"
    test_engine = db_module.get_engine(f"sqlite:///{db_file}")

    monkeypatch.setattr(db_module, "engine", test_engine)
    monkeypatch.setattr(main_module, "engine", test_engine)

    def _get_test_session():
        with Session(test_engine) as session:
            yield session

    main_module.app.dependency_overrides[db_module.get_session] = _get_test_session
    db_module.init_db(test_engine)
    with Session(test_engine) as session:
        seed_defaults(session)

    yield test_engine
    main_module.app.dependency_overrides.clear()


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.api_token}"}


def test_siri_endpoints_require_bearer_token(isolated_db) -> None:
    """Missing or invalid Bearer token returns HTTP 401 with exact detail."""
    client = TestClient(main_module.app)
    endpoints = [
        ("GET", "/api/siri/today"),
        ("GET", "/api/siri/next"),
        ("POST", "/api/siri/tasks"),
        ("POST", "/api/siri/complete-current"),
    ]
    for method, path in endpoints:
        no_hdr = client.request(method, path)
        assert no_hdr.status_code == 401
        assert no_hdr.json() == {"detail": "Invalid or missing bearer token"}

        bad_hdr = client.request(method, path, headers={"Authorization": "Bearer wrong"})
        assert bad_hdr.status_code == 401
        assert bad_hdr.json() == {"detail": "Invalid or missing bearer token"}


def test_siri_today(isolated_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """GET /api/siri/today returns 200 with date, blocks, and spoken_summary."""
    monkeypatch.setattr(siri_router, "now_in_tz", lambda: datetime(2026, 12, 1, 8, 30))
    client = TestClient(main_module.app)
    resp = client.get("/api/siri/today", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == "2026-12-01"
    assert len(body["blocks"]) == 3
    assert "Morning Deep Work" in body["spoken_summary"]


def test_siri_next(isolated_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """GET /api/siri/next returns 200 with next block or null and spoken_summary."""
    client = TestClient(main_module.app)

    monkeypatch.setattr(siri_router, "now_in_tz", lambda: datetime(2026, 12, 1, 8, 30))
    resp = client.get("/api/siri/next", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["block"]["title"] == "Morning Deep Work"
    assert "Morning Deep Work" in body["spoken_summary"]

    # After 17:00 on weekday, no remaining blocks
    monkeypatch.setattr(siri_router, "now_in_tz", lambda: datetime(2026, 12, 1, 21, 0))
    empty_resp = client.get("/api/siri/next", headers=_auth_headers())
    assert empty_resp.status_code == 200
    assert empty_resp.json()["block"] is None
    assert "no upcoming blocks" in empty_resp.json()["spoken_summary"].lower()


def test_siri_create_task(isolated_db) -> None:
    """POST /api/siri/tasks creates pending task (201) or returns 400 on validation error."""
    client = TestClient(main_module.app)

    bad_resp = client.post(
        "/api/siri/tasks",
        json={"title": " ", "duration_minutes": 30},
        headers=_auth_headers(),
    )
    assert bad_resp.status_code == 400

    ok_resp = client.post(
        "/api/siri/tasks",
        json={
            "title": "Clean Kitchen",
            "category": "Domestic",
            "duration_minutes": 25,
            "priority": 2,
            "preferred_window": "evening",
        },
        headers=_auth_headers(),
    )
    assert ok_resp.status_code == 201
    body = ok_resp.json()
    assert body["task"]["status"] == "pending"
    assert body["task"]["title"] == "Clean Kitchen"
    assert "Clean Kitchen" in body["spoken_summary"]

    with Session(isolated_db) as session:
        saved = session.exec(select(Task).where(Task.title == "Clean Kitchen")).first()
        assert saved is not None
        assert saved.status == "pending"


def test_siri_complete_current(isolated_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """POST /api/siri/complete-current marks active block done (200) or 404."""
    client = TestClient(main_module.app)

    # Saturday with no blocks -> 404
    monkeypatch.setattr(siri_router, "now_in_tz", lambda: datetime(2026, 12, 5, 10, 0))
    none_resp = client.post("/api/siri/complete-current", headers=_auth_headers())
    assert none_resp.status_code == 404
    assert none_resp.json()["detail"] == "No active block"
    assert "spoken_summary" in none_resp.json()

    # Tuesday at 10:00 -> Morning Deep Work (09:00-12:00) is active
    monkeypatch.setattr(siri_router, "now_in_tz", lambda: datetime(2026, 12, 1, 10, 0))
    ok_resp = client.post("/api/siri/complete-current", headers=_auth_headers())
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["block"]["title"] == "Morning Deep Work"
    assert body["block"]["status"] == "done"
    assert "Morning Deep Work" in body["spoken_summary"]

    with Session(isolated_db) as session:
        blk = session.get(ScheduledBlock, body["block"]["id"])
        assert blk is not None
        assert blk.status == "done"
