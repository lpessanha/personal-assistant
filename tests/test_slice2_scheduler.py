from pathlib import Path

import pytest
from sqlalchemy import inspect
from sqlmodel import Session

from app import database as db_module
from app import main as main_module
from app.seed import seed_defaults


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
