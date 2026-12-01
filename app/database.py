from collections.abc import Generator

from sqlmodel import Session, SQLModel, create_engine

from app.config import settings


def get_engine(database_url: str | None = None):
    """Create a SQLAlchemy engine for the configured database URL."""
    url = database_url or settings.database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args)


engine = get_engine()


def init_db(target_engine=None) -> None:
    """Create all database tables if they do not exist."""
    SQLModel.metadata.create_all(target_engine or engine)


def get_session() -> Generator[Session]:
    """FastAPI dependency yielding a database session."""
    with Session(engine) as session:
        yield session
