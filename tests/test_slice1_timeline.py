import socket
import threading
import time
from datetime import date
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import Page, expect
from sqlmodel import Session, select

from app import database as db_module
from app import main as main_module
from app.models import Category, FixedBlock, ScheduledBlock
from app.routers import web as web_router
from app.seed import ensure_fixed_blocks_for_date, seed_defaults


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite database for each test."""
    db_file = tmp_path / "test_planner.db"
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


def test_seed_defaults_is_idempotent(isolated_db) -> None:
    with Session(isolated_db) as session:
        seed_defaults(session)
        categories = session.exec(select(Category)).all()
        fixed_blocks = session.exec(select(FixedBlock)).all()

    assert len(categories) == 4
    assert {c.name for c in categories} == {
        "Home-Office Work",
        "Skill Studies",
        "Percussion",
        "Domestic",
    }
    assert len(fixed_blocks) == 15  # 3 blocks * 5 weekdays


def test_health_endpoint(isolated_db) -> None:
    client = TestClient(main_module.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_today_view_and_status_toggle(isolated_db, monkeypatch: pytest.MonkeyPatch) -> None:
    # Tuesday 2026-12-01 (weekday)
    monkeypatch.setattr(web_router, "today_in_tz", lambda: date(2026, 12, 1))
    client = TestClient(main_module.app)

    resp = client.get("/")
    assert resp.status_code == 200
    assert "Morning Deep Work" in resp.text
    assert "Lunch &amp; Reset" in resp.text
    assert "Afternoon Home-Office" in resp.text

    with Session(isolated_db) as session:
        blocks = ensure_fixed_blocks_for_date(session, date(2026, 12, 1))
        first_id = blocks[0].id
        assert first_id is not None

    # Toggle to done via HTMX header
    done_resp = client.post(
        f"/blocks/{first_id}/status",
        data={"status": "done"},
        headers={"HX-Request": "true"},
    )
    assert done_resp.status_code == 200
    assert "done" in done_resp.text

    with Session(isolated_db) as session:
        updated = session.get(ScheduledBlock, first_id)
        assert updated is not None
        assert updated.status == "done"

    # Invalid status rejected
    bad_resp = client.post(f"/blocks/{first_id}/status", data={"status": "invalid"})
    assert bad_resp.status_code == 400


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_today_ui_playwright(isolated_db, monkeypatch: pytest.MonkeyPatch, page: Page) -> None:
    """Verify Today timeline rendering and HTMX Done toggle in a real browser."""
    monkeypatch.setattr(web_router, "today_in_tz", lambda: date(2026, 12, 1))
    port = _free_port()

    config = uvicorn.Config(main_module.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        # Wait for server to accept connections
        for _ in range(30):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)

        page.goto(f"http://127.0.0.1:{port}/")
        expect(page.get_by_role("heading", name="Morning Deep Work")).to_be_visible()
        expect(page.get_by_role("heading", name="Afternoon Home-Office")).to_be_visible()

        # Click Done on the first block
        first_card = page.locator("[id^='block-']").first
        first_card.get_by_role("button", name="Done").click()

        expect(first_card).to_contain_text("done")
        expect(first_card.get_by_role("button", name="Undo")).to_be_visible()

        # Reload and verify persistence in SQLite
        page.reload()
        reloaded_first = page.locator("[id^='block-']").first
        expect(reloaded_first).to_contain_text("done")
    finally:
        server.should_exit = True
        thread.join(timeout=5)
