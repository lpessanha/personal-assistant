import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app.config import settings
from app.database import get_session
from app.models import Category, ScheduledBlock, Task
from app.scheduler_engine import now_in_tz
from app.seed import ensure_fixed_blocks_for_date

router = APIRouter(prefix="/api/siri", tags=["siri"])

VALID_WINDOWS = {"any", "morning", "afternoon", "evening"}


def require_bearer_token(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Validate Authorization: Bearer <API_TOKEN> header."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not token or not secrets.compare_digest(token, settings.api_token):
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


class SiriTaskCreate(BaseModel):
    """Payload for creating a flexible task from Siri Shortcuts."""

    title: str
    category: str | None = None
    duration_minutes: int = 30
    priority: int = 2
    preferred_window: str = "any"


def _serialize_block(blk: ScheduledBlock) -> dict[str, object]:
    return {
        "id": blk.id,
        "title": blk.title,
        "schedule_date": blk.schedule_date.isoformat(),
        "start_dt": blk.start_dt.isoformat(),
        "end_dt": blk.end_dt.isoformat(),
        "status": blk.status,
    }


@router.get("/today", dependencies=[Depends(require_bearer_token)])
def siri_today(session: Annotated[Session, Depends(get_session)]) -> dict[str, object]:
    """Return today's schedule and a spoken summary for Siri."""
    today = now_in_tz().date()
    blocks = ensure_fixed_blocks_for_date(session, today)
    remaining = [b for b in blocks if b.status == "scheduled"]
    if remaining:
        items = ", ".join(f"{b.title} at {b.start_dt.strftime('%H:%M')}" for b in remaining)
        summary = f"You have {len(remaining)} remaining block(s) today: {items}."
    else:
        summary = "You have no remaining scheduled blocks today."

    return {
        "date": today.isoformat(),
        "blocks": [_serialize_block(b) for b in blocks],
        "spoken_summary": summary,
    }


@router.get("/next", dependencies=[Depends(require_bearer_token)])
def siri_next(session: Annotated[Session, Depends(get_session)]) -> dict[str, object]:
    """Return the current or next scheduled block and a spoken summary."""
    now = now_in_tz()
    blocks = ensure_fixed_blocks_for_date(session, now.date())
    next_blk = next((b for b in blocks if b.status == "scheduled" and b.end_dt > now), None)
    if next_blk is None:
        return {"block": None, "spoken_summary": "You have no upcoming blocks left today."}

    summary = (
        f"Next is {next_blk.title} from {next_blk.start_dt.strftime('%H:%M')} "
        f"to {next_blk.end_dt.strftime('%H:%M')}."
    )
    return {"block": _serialize_block(next_blk), "spoken_summary": summary}


@router.post("/tasks", dependencies=[Depends(require_bearer_token)])
def siri_create_task(
    payload: SiriTaskCreate,
    session: Annotated[Session, Depends(get_session)],
) -> JSONResponse:
    """Create a pending flexible task via Siri."""
    clean_title = payload.title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Title must not be empty")
    if not 5 <= payload.duration_minutes <= 480:
        raise HTTPException(status_code=400, detail="duration_minutes must be between 5 and 480")
    if payload.priority not in {1, 2, 3}:
        raise HTTPException(status_code=400, detail="priority must be 1, 2, or 3")
    if payload.preferred_window not in VALID_WINDOWS:
        raise HTTPException(status_code=400, detail="Invalid preferred_window")

    categories = list(session.exec(select(Category)).all())
    chosen_cat: Category | None = None
    if payload.category:
        target_name = payload.category.strip().lower()
        chosen_cat = next((c for c in categories if c.name.lower() == target_name), None)
        if chosen_cat is None:
            raise HTTPException(status_code=400, detail="Unknown category")
    elif categories:
        chosen_cat = categories[0]

    if chosen_cat is None or chosen_cat.id is None:
        raise HTTPException(status_code=400, detail="No categories available")

    task = Task(
        title=clean_title,
        category_id=chosen_cat.id,
        duration_minutes=payload.duration_minutes,
        priority=payload.priority,
        preferred_window=payload.preferred_window,
        status="pending",
    )
    session.add(task)
    session.commit()
    session.refresh(task)

    summary = f"Added {task.title} for {task.duration_minutes} minutes."
    return JSONResponse(
        status_code=201,
        content={
            "task": {
                "id": task.id,
                "title": task.title,
                "duration_minutes": task.duration_minutes,
                "priority": task.priority,
                "preferred_window": task.preferred_window,
                "status": task.status,
            },
            "spoken_summary": summary,
        },
    )


@router.post("/complete-current", dependencies=[Depends(require_bearer_token)])
def siri_complete_current(session: Annotated[Session, Depends(get_session)]) -> JSONResponse:
    """Mark the currently active (or most recently started) scheduled block as done."""
    now = now_in_tz()
    blocks = ensure_fixed_blocks_for_date(session, now.date())

    active = next(
        (b for b in blocks if b.status == "scheduled" and b.start_dt <= now < b.end_dt),
        None,
    )
    if active is None:
        started = [b for b in blocks if b.status == "scheduled" and b.start_dt <= now]
        active = started[-1] if started else None

    if active is None:
        return JSONResponse(
            status_code=404,
            content={
                "detail": "No active block",
                "spoken_summary": "You have no active scheduled block to complete.",
            },
        )

    active.status = "done"
    session.add(active)
    session.commit()
    session.refresh(active)

    return JSONResponse(
        status_code=200,
        content={
            "block": _serialize_block(active),
            "spoken_summary": f"Marked {active.title} as done.",
        },
    )
