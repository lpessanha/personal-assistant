import secrets
from datetime import timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from icalendar import Alarm, Calendar, Event
from sqlmodel import Session, select

from app.config import settings
from app.database import get_session
from app.models import Category
from app.routers.web import today_in_tz
from app.seed import ensure_fixed_blocks_for_date

router = APIRouter(prefix="/api", tags=["calendar"])


@router.get("/calendar.ics")
def get_calendar_feed(
    session: Annotated[Session, Depends(get_session)],
    token: Annotated[str | None, Query()] = None,
) -> Response:
    """Return an RFC-5545 .ics calendar feed for yesterday through +14 days."""
    if not token or not secrets.compare_digest(token, settings.api_token):
        raise HTTPException(status_code=401, detail="Invalid or missing token")

    tz = ZoneInfo(settings.timezone)
    today = today_in_tz()
    categories = {c.id: c for c in session.exec(select(Category)).all() if c.id is not None}

    cal = Calendar()
    cal.add("prodid", "-//Personal Planner//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", "Personal Planner")
    cal.add("x-wr-timezone", settings.timezone)

    for offset in range(-1, 15):
        day = today + timedelta(days=offset)
        blocks = ensure_fixed_blocks_for_date(session, day)
        for blk in blocks:
            if blk.status not in {"scheduled", "done"}:
                continue

            cat = categories.get(blk.category_id)
            event = Event()
            event.add("uid", f"block-{blk.id}@personal-planner.local")
            event.add("summary", blk.title)
            event.add("dtstart", blk.start_dt.replace(tzinfo=tz))
            event.add("dtend", blk.end_dt.replace(tzinfo=tz))
            if cat is not None:
                event.add("categories", [cat.name])
            event.add("description", f"Status: {blk.status}")

            alarm = Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("description", f"Starting soon: {blk.title}")
            alarm.add("trigger", timedelta(minutes=-settings.notify_minutes_before))
            event.add_component(alarm)

            cal.add_component(event)

    return Response(content=cal.to_ical(), media_type="text/calendar; charset=utf-8")
