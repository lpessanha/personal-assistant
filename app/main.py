from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from app.database import engine, init_db
from app.routers.web import router as web_router
from app.seed import seed_defaults

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize database tables and seed defaults on startup."""
    init_db()
    with Session(engine) as session:
        seed_defaults(session)
    yield


app = FastAPI(
    title="Personal Planner",
    description="Self-hosted time-blocking & auto-scheduling planner for iPhone 15",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(web_router)
