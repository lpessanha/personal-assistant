from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from app.config import settings
from app.database import engine, init_db
from app.notifier import check_and_notify_upcoming_blocks, send_morning_briefing
from app.routers.calendar import router as calendar_router
from app.routers.siri import router as siri_router
from app.routers.web import router as web_router
from app.seed import seed_defaults

BASE_DIR = Path(__file__).resolve().parent


def _notification_tick() -> None:
    """Run periodic pre-block and morning briefing checks."""
    with Session(engine) as session:
        check_and_notify_upcoming_blocks(session)
        send_morning_briefing(session)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize database tables, seed defaults, and start background scheduler."""
    init_db()
    with Session(engine) as session:
        seed_defaults(session)

    scheduler = BackgroundScheduler(timezone=settings.timezone)
    scheduler.add_job(_notification_tick, "interval", seconds=60, id="notification_tick")
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="Personal Planner",
    description="Self-hosted time-blocking & auto-scheduling planner for iPhone 15",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(web_router)
app.include_router(calendar_router)
app.include_router(siri_router)
