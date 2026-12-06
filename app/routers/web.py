from datetime import date, datetime, time
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, select

from app.config import settings
from app.database import get_session
from app.models import Category, FixedBlock, ScheduledBlock, Task
from app.notifier import send_ntfy_notification
from app.scheduler_engine import auto_schedule_day
from app.seed import ensure_fixed_blocks_for_date

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

VALID_STATUSES = {"scheduled", "done", "skipped"}
VALID_WINDOWS = {"any", "morning", "afternoon", "evening"}
WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def today_in_tz() -> date:
    """Return the current date in the configured timezone."""
    return datetime.now(ZoneInfo(settings.timezone)).date()


@router.get("/health", response_class=JSONResponse)
def health() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok"}


@router.get("/", response_class=HTMLResponse)
def today_view(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    overflow: int = 0,
) -> HTMLResponse:
    """Render the Today timeline."""
    target_date = today_in_tz()
    blocks = ensure_fixed_blocks_for_date(session, target_date)
    categories = {c.id: c for c in session.exec(select(Category)).all() if c.id is not None}

    done_count = sum(1 for b in blocks if b.status == "done")
    remaining_count = sum(1 for b in blocks if b.status == "scheduled")

    return templates.TemplateResponse(
        request=request,
        name="today.html",
        context={
            "today_date": target_date,
            "blocks": blocks,
            "categories": categories,
            "done_count": done_count,
            "remaining_count": remaining_count,
            "total_count": len(blocks),
            "overflow_count": overflow,
        },
    )


@router.post("/schedule/auto", response_model=None)
def trigger_auto_schedule(
    session: Annotated[Session, Depends(get_session)],
    schedule_date: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Auto-schedule pending tasks into free windows for the target date."""
    if schedule_date.strip():
        try:
            target_date = date.fromisoformat(schedule_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid schedule_date") from exc
    else:
        target_date = today_in_tz()

    result = auto_schedule_day(session, target_date)
    overflow = len(result.overflow_tasks)
    return RedirectResponse(url=f"/?overflow={overflow}", status_code=303)


@router.post("/blocks/{block_id}/status", response_model=None)
def update_block_status(
    block_id: int,
    request: Request,
    status: Annotated[str, Form()],
    session: Annotated[Session, Depends(get_session)],
) -> HTMLResponse | RedirectResponse:
    """Update a scheduled block's status (scheduled, done, skipped)."""
    if status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid block status")

    block = session.get(ScheduledBlock, block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="Scheduled block not found")

    block.status = status
    session.add(block)
    session.commit()
    session.refresh(block)

    if request.headers.get("HX-Request") == "true":
        category = session.get(Category, block.category_id)
        return templates.TemplateResponse(
            request=request,
            name="partials/block_card.html",
            context={"block": block, "category": category},
        )

    return RedirectResponse(url="/", status_code=303)


@router.get("/fixed", response_class=HTMLResponse)
def list_fixed_blocks(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> HTMLResponse:
    """Render Fixed Blocks management view."""
    fixed_blocks = session.exec(
        select(FixedBlock).order_by(FixedBlock.day_of_week, FixedBlock.start_time)  # type: ignore[arg-type]
    ).all()
    categories = {c.id: c for c in session.exec(select(Category)).all() if c.id is not None}
    return templates.TemplateResponse(
        request=request,
        name="fixed.html",
        context={
            "fixed_blocks": fixed_blocks,
            "categories": categories,
            "weekday_names": WEEKDAY_NAMES,
        },
    )


@router.post("/fixed", response_model=None)
def create_fixed_block(
    title: Annotated[str, Form()],
    category_id: Annotated[int, Form()],
    start_time: Annotated[str, Form()],
    end_time: Annotated[str, Form()],
    session: Annotated[Session, Depends(get_session)],
    day_of_week: Annotated[str, Form()] = "",
    specific_date: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Create a new active fixed block."""
    clean_title = title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Title must not be empty")
    if session.get(Category, category_id) is None:
        raise HTTPException(status_code=400, detail="Invalid category_id")

    try:
        parsed_start = time.fromisoformat(start_time)
        parsed_end = time.fromisoformat(end_time)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid time format") from exc

    if parsed_end <= parsed_start:
        raise HTTPException(status_code=400, detail="end_time must be after start_time")

    parsed_dow: int | None = None
    if day_of_week.strip():
        try:
            parsed_dow = int(day_of_week)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid day_of_week") from exc
        if not 0 <= parsed_dow <= 6:
            raise HTTPException(status_code=400, detail="day_of_week must be 0..6")

    parsed_date: date | None = None
    if specific_date.strip():
        try:
            parsed_date = date.fromisoformat(specific_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid specific_date") from exc

    fb = FixedBlock(
        title=clean_title,
        category_id=category_id,
        day_of_week=parsed_dow,
        specific_date=parsed_date,
        start_time=parsed_start,
        end_time=parsed_end,
        is_active=True,
    )
    session.add(fb)
    session.commit()
    return RedirectResponse(url="/fixed", status_code=303)


@router.post("/fixed/{fixed_id}/toggle", response_model=None)
def toggle_fixed_block(
    fixed_id: int,
    session: Annotated[Session, Depends(get_session)],
) -> RedirectResponse:
    """Toggle active state of a fixed block."""
    fb = session.get(FixedBlock, fixed_id)
    if fb is None:
        raise HTTPException(status_code=404, detail="Fixed block not found")
    fb.is_active = not fb.is_active
    session.add(fb)
    session.commit()
    return RedirectResponse(url="/fixed", status_code=303)


@router.get("/tasks", response_class=HTMLResponse)
def list_tasks(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> HTMLResponse:
    """Render Flexible Tasks inbox."""
    tasks = session.exec(
        select(Task).order_by(Task.status, Task.priority.desc())  # type: ignore[attr-defined]
    ).all()
    categories = {c.id: c for c in session.exec(select(Category)).all() if c.id is not None}
    return templates.TemplateResponse(
        request=request,
        name="tasks.html",
        context={"tasks": tasks, "categories": categories},
    )


@router.post("/tasks", response_model=None)
def create_task(
    title: Annotated[str, Form()],
    category_id: Annotated[int, Form()],
    duration_minutes: Annotated[int, Form()],
    session: Annotated[Session, Depends(get_session)],
    priority: Annotated[int, Form()] = 2,
    due_date: Annotated[str, Form()] = "",
    preferred_window: Annotated[str, Form()] = "any",
) -> RedirectResponse:
    """Create a pending flexible task."""
    clean_title = title.strip()
    if not clean_title:
        raise HTTPException(status_code=400, detail="Title must not be empty")
    if not 5 <= duration_minutes <= 480:
        raise HTTPException(status_code=400, detail="duration_minutes must be between 5 and 480")
    if priority not in {1, 2, 3}:
        raise HTTPException(status_code=400, detail="priority must be 1, 2, or 3")
    if preferred_window not in VALID_WINDOWS:
        raise HTTPException(status_code=400, detail="Invalid preferred_window")
    if session.get(Category, category_id) is None:
        raise HTTPException(status_code=400, detail="Invalid category_id")

    parsed_due: date | None = None
    if due_date.strip():
        try:
            parsed_due = date.fromisoformat(due_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid due_date") from exc

    task = Task(
        title=clean_title,
        category_id=category_id,
        duration_minutes=duration_minutes,
        priority=priority,
        due_date=parsed_due,
        preferred_window=preferred_window,
        status="pending",
    )
    session.add(task)
    session.commit()
    return RedirectResponse(url="/tasks", status_code=303)


@router.post("/tasks/{task_id}/delete", response_model=None)
def delete_task(
    task_id: int,
    session: Annotated[Session, Depends(get_session)],
) -> RedirectResponse:
    """Delete a task and detach it from any historical scheduled blocks."""
    task = session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    linked_blocks = session.exec(
        select(ScheduledBlock).where(ScheduledBlock.task_id == task_id)
    ).all()
    for blk in linked_blocks:
        blk.task_id = None
        session.add(blk)
    session.delete(task)
    session.commit()
    return RedirectResponse(url="/tasks", status_code=303)


@router.get("/setup", response_class=HTMLResponse)
def setup_view(request: Request) -> HTMLResponse:
    """Render iPhone 15 integration setup page."""
    base_url = str(request.base_url).rstrip("/")
    ics_url = f"{base_url}/api/calendar.ics?token={settings.api_token}"
    return templates.TemplateResponse(
        request=request,
        name="setup.html",
        context={
            "ntfy_url": settings.ntfy_url,
            "ntfy_topic": settings.ntfy_topic,
            "ics_url": ics_url,
        },
    )


@router.post("/setup/test-notification", response_class=JSONResponse)
def send_test_notification() -> dict[str, str]:
    """Send a test push notification via ntfy."""
    ok = send_ntfy_notification(
        title="Planner Test Notification",
        message="Your iPhone 15 notifications are working!",
        tags="white_check_mark",
    )
    if not ok:
        raise HTTPException(status_code=502, detail="Failed to send notification to ntfy")
    return {"status": "sent"}
