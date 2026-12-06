from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from icalendar import Calendar
from sqlmodel import Session, select

from app import database as db_module
from app import main as main_module
from app.config import settings
from app.models import Category, ScheduledBlock
from app.routers import calendar as calendar_router
from app.seed import seed_defaults


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite database for calendar feed tests."""
    db_file = tmp_path / "test_slice4.db"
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


def test_calendar_feed_requires_valid_token(isolated_db) -> None:
    """Missing or invalid token returns HTTP 401 with exact detail."""
    client = TestClient(main_module.app)

    missing_resp = client.get("/api/calendar.ics")
    assert missing_resp.status_code == 401
    assert missing_resp.json() == {"detail": "Invalid or missing token"}

    bad_resp = client.get("/api/calendar.ics?token=wrong-token")
    assert bad_resp.status_code == 401
    assert bad_resp.json() == {"detail": "Invalid or missing token"}


def test_calendar_feed_events_and_valarm(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valid token returns 200 text/calendar with scheduled & done VEVENTs and VALARM, excluding skipped."""
    target_day = date(2026, 12, 5)  # Saturday (no weekday fixed blocks)
    monkeypatch.setattr(calendar_router, "today_in_tz", lambda: target_day)

    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None

        # Yesterday (included), Today done (included), Today skipped (excluded), +15d (excluded)
        session.add_all(
            [
                ScheduledBlock(
                    schedule_date=target_day - timedelta(days=1),
                    title="Yesterday Block",
                    category_id=cat.id,
                    start_dt=datetime(2026, 12, 4, 19, 0),
                    end_dt=datetime(2026, 12, 4, 20, 0),
                    status="scheduled",
                ),
                ScheduledBlock(
                    schedule_date=target_day,
                    title="Done Practice",
                    category_id=cat.id,
                    start_dt=datetime(2026, 12, 5, 10, 0),
                    end_dt=datetime(2026, 12, 5, 11, 0),
                    status="done",
                ),
                ScheduledBlock(
                    schedule_date=target_day,
                    title="Skipped Chore",
                    category_id=cat.id,
                    start_dt=datetime(2026, 12, 5, 15, 0),
                    end_dt=datetime(2026, 12, 5, 16, 0),
                    status="skipped",
                ),
                ScheduledBlock(
                    schedule_date=target_day + timedelta(days=15),
                    title="Out Of Range",
                    category_id=cat.id,
                    start_dt=datetime(2026, 12, 20, 10, 0),
                    end_dt=datetime(2026, 12, 20, 11, 0),
                    status="scheduled",
                ),
            ]
        )
        session.commit()

    client = TestClient(main_module.app)
    resp = client.get(f"/api/calendar.ics?token={settings.api_token}")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/calendar; charset=utf-8"

    cal = Calendar.from_ical(resp.content)
    vevents = [comp for comp in cal.walk() if comp.name == "VEVENT"]
    summaries = {str(ev.get("SUMMARY")) for ev in vevents}

    assert "Yesterday Block" in summaries
    assert "Done Practice" in summaries
    assert "Skipped Chore" not in summaries
    assert "Out Of Range" not in summaries

    # Verify VALARM trigger is -NOTIFY_MINUTES_BEFORE minutes
    done_event = next(ev for ev in vevents if str(ev.get("SUMMARY")) == "Done Practice")
    valarms = [comp for comp in done_event.subcomponents if comp.name == "VALARM"]
    assert len(valarms) == 1
    assert valarms[0].get("TRIGGER").dt == timedelta(minutes=-settings.notify_minutes_before)
