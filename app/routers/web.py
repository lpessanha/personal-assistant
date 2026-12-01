from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, select

from app.config import settings
from app.database import get_session
from app.models import Category, ScheduledBlock
from app.seed import ensure_fixed_blocks_for_date

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

VALID_STATUSES = {"scheduled", "done", "skipped"}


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
) -> HTMLResponse:
    """Render the Today fixed-block timeline."""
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
        },
    )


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
