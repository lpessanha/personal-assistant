from datetime import date, datetime, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlmodel import Session, select

from app import database as db_module
from app import main as main_module
from app import scheduler_engine
from app.models import Category, FixedBlock, ScheduledBlock, Task
from app.routers import web as web_router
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
        created = session.exec(
            select(FixedBlock).where(FixedBlock.title == "Saturday Practice")
        ).first()
        assert created is not None
        assert created.is_active is True
        assert created.start_time == time(10, 0)
        assert created.end_time == time(11, 30)


def test_fixed_block_toggle_preserves_history(isolated_db) -> None:
    """POST /fixed/{id}/toggle deactivates block and preserves historical done/skipped."""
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


def test_auto_schedule_preserves_done_and_fixed_with_buffer(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /schedule/auto preserves fixed/done/skipped blocks with 5m buffer from rounded now."""
    target_day = date(2026, 12, 1)  # Tuesday (09-12, 12-13, 13-17 fixed)
    # 16:47 -> rounds up to 16:50; afternoon fixed block ends at 17:00 -> next free is 17:05
    fake_now = datetime(2026, 12, 1, 16, 47)
    monkeypatch.setattr(web_router, "today_in_tz", lambda: target_day)
    monkeypatch.setattr(scheduler_engine, "now_in_tz", lambda: fake_now)

    with Session(isolated_db) as session:
        cat = session.exec(select(Category).where(Category.name == "Percussion")).first()
        assert cat is not None and cat.id is not None

        # Pre-existing done flexible block earlier in the day & skipped block at 18:00
        done_task = Task(
            title="Done Warmup", category_id=cat.id, duration_minutes=30, status="scheduled"
        )
        skipped_task = Task(
            title="Skipped Etude", category_id=cat.id, duration_minutes=30, status="scheduled"
        )
        unstarted_task = Task(
            title="Old Unstarted", category_id=cat.id, duration_minutes=30, status="scheduled"
        )
        new_task = Task(
            title="Evening Practice", category_id=cat.id, duration_minutes=45, priority=3
        )
        session.add_all([done_task, skipped_task, unstarted_task, new_task])
        session.commit()
        for t in (done_task, skipped_task, unstarted_task):
            session.refresh(t)

        session.add_all(
            [
                ScheduledBlock(
                    schedule_date=target_day,
                    title="Done Warmup",
                    category_id=cat.id,
                    task_id=done_task.id,
                    start_dt=datetime(2026, 12, 1, 8, 0),
                    end_dt=datetime(2026, 12, 1, 8, 30),
                    status="done",
                ),
                ScheduledBlock(
                    schedule_date=target_day,
                    title="Skipped Etude",
                    category_id=cat.id,
                    task_id=skipped_task.id,
                    start_dt=datetime(2026, 12, 1, 18, 0),
                    end_dt=datetime(2026, 12, 1, 18, 30),
                    status="skipped",
                ),
                ScheduledBlock(
                    schedule_date=target_day,
                    title="Old Unstarted",
                    category_id=cat.id,
                    task_id=unstarted_task.id,
                    start_dt=datetime(2026, 12, 1, 19, 0),
                    end_dt=datetime(2026, 12, 1, 19, 30),
                    status="scheduled",
                ),
            ]
        )
        session.commit()

    client = TestClient(main_module.app)
    resp = client.post("/schedule/auto", follow_redirects=False)
    assert resp.status_code == 303

    with Session(isolated_db) as session:
        blocks = session.exec(
            select(ScheduledBlock)
            .where(ScheduledBlock.schedule_date == target_day)
            .order_by(ScheduledBlock.start_dt)  # type: ignore[arg-type]
        ).all()
        titles = {b.title: b for b in blocks}
        assert "Morning Deep Work" in titles
        assert titles["Done Warmup"].status == "done"
        assert titles["Skipped Etude"].status == "skipped"
        # Afternoon Home-Office ends at 17:00 -> 5m buffer -> Evening Practice starts at 17:05
        assert titles["Evening Practice"].start_dt == datetime(2026, 12, 1, 17, 5)
        assert titles["Evening Practice"].end_dt == datetime(2026, 12, 1, 17, 50)
        # Re-packed Old Unstarted starts at 18:35 (5m after Skipped Etude 18:00-18:30)
        assert titles["Old Unstarted"].start_dt == datetime(2026, 12, 1, 18, 35)


def test_auto_schedule_ranking_and_preferred_window(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scheduler ranks by priority, due_date, category deficit, and honors preferred_window."""
    # Saturday 2026-12-05 (no weekday fixed blocks)
    target_day = date(2026, 12, 5)
    monkeypatch.setattr(scheduler_engine, "now_in_tz", lambda: datetime(2026, 12, 5, 6, 0))

    with Session(isolated_db) as session:
        perc = session.exec(select(Category).where(Category.name == "Percussion")).first()
        skill = session.exec(select(Category).where(Category.name == "Skill Studies")).first()
        assert perc is not None and perc.id is not None
        assert skill is not None and skill.id is not None

        t_low = Task(
            title="Low Prio Morning",
            category_id=perc.id,
            duration_minutes=30,
            priority=1,
            preferred_window="morning",
        )
        t_high_evening = Task(
            title="High Prio Evening",
            category_id=perc.id,
            duration_minutes=60,
            priority=3,
            preferred_window="evening",
        )
        t_med_early_due = Task(
            title="Med Prio Early Due",
            category_id=skill.id,
            duration_minutes=30,
            priority=2,
            due_date=date(2026, 12, 5),
            preferred_window="morning",
        )
        t_med_late_due = Task(
            title="Med Prio Late Due",
            category_id=perc.id,
            duration_minutes=30,
            priority=2,
            due_date=date(2026, 12, 10),
            preferred_window="morning",
        )
        session.add_all([t_low, t_high_evening, t_med_early_due, t_med_late_due])
        session.commit()

        result = scheduler_engine.auto_schedule_day(session, target_day)
        by_title = {b.title: b for b in result.scheduled_blocks}

        # Evening task placed at 18:00 (start of evening window)
        assert by_title["High Prio Evening"].start_dt == datetime(2026, 12, 5, 18, 0)
        # Early due date beats late due date in morning (06:00 vs 06:35)
        assert by_title["Med Prio Early Due"].start_dt == datetime(2026, 12, 5, 6, 0)
        assert by_title["Med Prio Late Due"].start_dt == datetime(2026, 12, 5, 6, 35)
        # Low prio placed after both medium prio tasks
        assert by_title["Low Prio Morning"].start_dt == datetime(2026, 12, 5, 7, 10)


def test_auto_schedule_overflow_remains_pending(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tasks that do not fit in remaining windows stay pending and are reported as overflow."""
    target_day = date(2026, 12, 5)
    # 21:10 -> only 50 minutes left until 22:00
    monkeypatch.setattr(scheduler_engine, "now_in_tz", lambda: datetime(2026, 12, 5, 21, 10))

    with Session(isolated_db) as session:
        cat = session.exec(select(Category)).first()
        assert cat is not None and cat.id is not None

        too_big = Task(title="Too Big Task", category_id=cat.id, duration_minutes=90, priority=3)
        fits = Task(title="Fits Task", category_id=cat.id, duration_minutes=30, priority=1)
        session.add_all([too_big, fits])
        session.commit()

        result = scheduler_engine.auto_schedule_day(session, target_day)
        assert [t.title for t in result.overflow_tasks] == ["Too Big Task"]
        assert [b.title for b in result.scheduled_blocks] == ["Fits Task"]

        refreshed_big = session.exec(select(Task).where(Task.title == "Too Big Task")).first()
        assert refreshed_big is not None
        assert refreshed_big.status == "pending"
