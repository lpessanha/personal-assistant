from datetime import date, datetime, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlmodel import Session, select

from app import database as db_module
from app import main as main_module
from app.models import Category, FixedBlock, ScheduledBlock, Task
from app.seed import ensure_fixed_blocks_for_date, seed_defaults


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite database migrated via Alembic."""
    db_file = tmp_path / "test_slice2.db"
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


def test_alembic_migrations_upgrade_head(tmp_path: Path) -> None:
    """Alembic migrations create all expected tables and columns on an empty DB."""
    db_file = tmp_path / "fresh_alembic.db"
    fresh_engine = db_module.get_engine(f"sqlite:///{db_file}")
    db_module.init_db(fresh_engine)

    inspector = inspect(fresh_engine)
    tables = set(inspector.get_table_names())
    assert {"category", "fixedblock", "task", "scheduledblock", "alembic_version"} <= tables

    scheduled_cols = {col["name"] for col in inspector.get_columns("scheduledblock")}
    assert "task_id" in scheduled_cols


def test_fixed_block_create_and_validation(isolated_db) -> None:
    """GET /fixed returns 200; POST /fixed creates active block or returns 400 on bad time range."""
    client = TestClient(main_module.app)
    get_resp = client.get("/fixed")
    assert get_resp.status_code == 200

    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None
        cat_id = cat.id

    bad_resp = client.post(
        "/fixed",
        data={
            "title": "Invalid Range",
            "category_id": str(cat_id),
            "day_of_week": "5",
            "start_time": "14:00",
            "end_time": "13:00",
        },
        follow_redirects=False,
    )
    assert bad_resp.status_code == 400

    ok_resp = client.post(
        "/fixed",
        data={
            "title": "Saturday Practice",
            "category_id": str(cat_id),
            "day_of_week": "5",
            "start_time": "10:00",
            "end_time": "11:30",
        },
        follow_redirects=False,
    )
    assert ok_resp.status_code == 303

    with Session(isolated_db) as session:
        created = session.exec(select(FixedBlock).where(FixedBlock.title == "Saturday Practice")).first()
        assert created is not None
        assert created.is_active is True
        assert created.start_time == time(10, 0)
        assert created.end_time == time(11, 30)


def test_fixed_block_toggle_preserves_history(isolated_db) -> None:
    """POST /fixed/{id}/toggle deactivates block, stops future materialization, preserves done/skipped."""
    client = TestClient(main_module.app)

    missing_resp = client.post("/fixed/99999/toggle", follow_redirects=False)
    assert missing_resp.status_code == 404

    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None
        fb = FixedBlock(
            title="Weekly Sync",
            category_id=cat.id,
            day_of_week=2,
            start_time=time(15, 0),
            end_time=time(16, 0),
            is_active=True,
        )
        session.add(fb)
        session.commit()
        session.refresh(fb)
        assert fb.id is not None
        fb_id = fb.id

        # Materialize for a Wednesday and mark done
        hist_date = date(2026, 12, 2)
        blocks = ensure_fixed_blocks_for_date(session, hist_date)
        hist_block = next(b for b in blocks if b.fixed_block_id == fb_id)
        hist_block.status = "done"
        session.add(hist_block)
        session.commit()

    toggle_resp = client.post(f"/fixed/{fb_id}/toggle", follow_redirects=False)
    assert toggle_resp.status_code == 303

    with Session(isolated_db) as session:
        toggled = session.get(FixedBlock, fb_id)
        assert toggled is not None
        assert toggled.is_active is False

        # Historical done block still exists
        hist = session.exec(
            select(ScheduledBlock).where(
                ScheduledBlock.schedule_date == date(2026, 12, 2),
                ScheduledBlock.fixed_block_id == fb_id,
            )
        ).first()
        assert hist is not None
        assert hist.status == "done"

        # Future Wednesday does not materialize deactivated fixed block
        future_blocks = ensure_fixed_blocks_for_date(session, date(2026, 12, 9))
        assert all(b.fixed_block_id != fb_id for b in future_blocks)


def test_task_create_and_validation(isolated_db) -> None:
    """GET /tasks returns 200; POST /tasks creates pending task or returns 400 on invalid fields."""
    client = TestClient(main_module.app)
    assert client.get("/tasks").status_code == 200

    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None
        cat_id = cat.id

    empty_title = client.post(
        "/tasks",
        data={"title": "   ", "category_id": str(cat_id), "duration_minutes": "30"},
        follow_redirects=False,
    )
    assert empty_title.status_code == 400

    too_short = client.post(
        "/tasks",
        data={"title": "Too short", "category_id": str(cat_id), "duration_minutes": "4"},
        follow_redirects=False,
    )
    assert too_short.status_code == 400

    too_long = client.post(
        "/tasks",
        data={"title": "Too long", "category_id": str(cat_id), "duration_minutes": "481"},
        follow_redirects=False,
    )
    assert too_long.status_code == 400

    ok_resp = client.post(
        "/tasks",
        data={
            "title": "Practice Paradiddles",
            "category_id": str(cat_id),
            "duration_minutes": "45",
            "priority": "3",
            "preferred_window": "evening",
        },
        follow_redirects=False,
    )
    assert ok_resp.status_code == 303

    with Session(isolated_db) as session:
        task = session.exec(select(Task).where(Task.title == "Practice Paradiddles")).first()
        assert task is not None
        assert task.status == "pending"
        assert task.duration_minutes == 45
        assert task.priority == 3


def test_task_delete(isolated_db) -> None:
    """POST /tasks/{id}/delete removes task (303) or returns 404 when missing."""
    client = TestClient(main_module.app)
    assert client.post("/tasks/99999/delete", follow_redirects=False).status_code == 404

    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None
        task = Task(title="Temp Chore", category_id=cat.id, duration_minutes=20)
        session.add(task)
        session.commit()
        session.refresh(task)
        assert task.id is not None
        task_id = task.id

    del_resp = client.post(f"/tasks/{task_id}/delete", follow_redirects=False)
    assert del_resp.status_code == 303

    with Session(isolated_db) as session:
        assert session.get(Task, task_id) is None
