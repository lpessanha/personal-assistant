from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import database as db_module
from app import main as main_module
from app import notifier
from app.models import Category, ScheduledBlock
from app.seed import seed_defaults


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite database for notifier tests."""
    notifier.reset_briefing_state()
    db_file = tmp_path / "test_slice3.db"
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


def test_pre_block_notification_and_idempotency(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Notifies once for scheduled blocks within NOTIFY_MINUTES_BEFORE and skips done/skipped/notified."""
    calls: list[dict] = []

    def fake_post(url, content, headers, timeout):
        calls.append({"url": url, "content": content, "headers": headers, "timeout": timeout})
        return httpx.Response(200)

    monkeypatch.setattr(httpx, "post", fake_post)

    now = datetime(2026, 12, 1, 8, 52)
    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None

        upcoming = ScheduledBlock(
            schedule_date=now.date(),
            title="Morning Deep Work",
            category_id=cat.id,
            start_dt=datetime(2026, 12, 1, 9, 0),  # 8m away (<= 10m)
            end_dt=datetime(2026, 12, 1, 12, 0),
            status="scheduled",
        )
        done_blk = ScheduledBlock(
            schedule_date=now.date(),
            title="Already Done",
            category_id=cat.id,
            start_dt=datetime(2026, 12, 1, 8, 55),
            end_dt=datetime(2026, 12, 1, 9, 0),
            status="done",
        )
        later_blk = ScheduledBlock(
            schedule_date=now.date(),
            title="Later Block",
            category_id=cat.id,
            start_dt=datetime(2026, 12, 1, 10, 0),  # 68m away
            end_dt=datetime(2026, 12, 1, 11, 0),
            status="scheduled",
        )
        session.add_all([upcoming, done_blk, later_blk])
        session.commit()
        session.refresh(upcoming)
        upcoming_id = upcoming.id

        count1 = notifier.check_and_notify_upcoming_blocks(session, current_dt=now)
        assert count1 == 1
        assert len(calls) == 1
        assert calls[0]["timeout"] == 5.0

        # Second check does not re-notify because notified_at is set
        count2 = notifier.check_and_notify_upcoming_blocks(session, current_dt=now)
        assert count2 == 0
        assert len(calls) == 1

        refreshed = session.get(ScheduledBlock, upcoming_id)
        assert refreshed is not None
        assert refreshed.notified_at == now


def test_notification_failure_leaves_notified_at_unset(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-2xx or timeout leaves notified_at as None and does not raise."""
    def fail_post(*args, **kwargs):
        raise httpx.TimeoutException("timed out after 5s")

    monkeypatch.setattr(httpx, "post", fail_post)

    now = datetime(2026, 12, 1, 8, 55)
    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None

        blk = ScheduledBlock(
            schedule_date=now.date(),
            title="Percussion",
            category_id=cat.id,
            start_dt=datetime(2026, 12, 1, 9, 0),
            end_dt=datetime(2026, 12, 1, 9, 45),
            status="scheduled",
        )
        session.add(blk)
        session.commit()
        session.refresh(blk)
        blk_id = blk.id

        count = notifier.check_and_notify_upcoming_blocks(session, current_dt=now)
        assert count == 0
        refreshed = session.get(ScheduledBlock, blk_id)
        assert refreshed is not None
        assert refreshed.notified_at is None


def test_morning_briefing_once_per_day(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Morning briefing sends at most once per day at/after 08:00 with block count and times."""
    sent_messages: list[str] = []

    def fake_post(url, content, headers, timeout):
        sent_messages.append(content.decode("utf-8"))
        return httpx.Response(200)

    monkeypatch.setattr(httpx, "post", fake_post)

    with Session(isolated_db) as session:
        # Before 08:00 -> does not send
        assert notifier.send_morning_briefing(session, datetime(2026, 12, 1, 7, 59)) is False
        assert len(sent_messages) == 0

        # At 08:00 -> sends once with 3 weekday blocks
        assert notifier.send_morning_briefing(session, datetime(2026, 12, 1, 8, 0)) is True
        assert len(sent_messages) == 1
        assert "3 block(s) today" in sent_messages[0]
        assert "09:00" in sent_messages[0]

        # Calling again same day -> does not send
        assert notifier.send_morning_briefing(session, datetime(2026, 12, 1, 8, 5)) is False
        assert len(sent_messages) == 1


def test_setup_and_test_notification_endpoint(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /setup returns 200; POST /setup/test-notification returns 200 on success or 502 on failure."""
    client = TestClient(main_module.app)
    assert client.get("/setup").status_code == 200

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: httpx.Response(200))
    ok_resp = client.post("/setup/test-notification")
    assert ok_resp.status_code == 200

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: httpx.Response(500))
    fail_resp = client.post("/setup/test-notification")
    assert fail_resp.status_code == 502
