import logging
from datetime import date, datetime, time, timedelta

import httpx
from sqlmodel import Session, select

from app.config import settings
from app.models import ScheduledBlock
from app.scheduler_engine import now_in_tz
from app.seed import ensure_fixed_blocks_for_date

logger = logging.getLogger(__name__)

_last_briefing_date: date | None = None


def reset_briefing_state() -> None:
    """Reset in-memory morning briefing tracker (for testing)."""
    global _last_briefing_date
    _last_briefing_date = None


def send_ntfy_notification(
    title: str,
    message: str,
    tags: str = "calendar",
    priority: str = "default",
) -> bool:
    """Send a push notification to the configured ntfy topic with a 5-second timeout."""
    url = f"{settings.ntfy_url.rstrip('/')}/{settings.ntfy_topic}"
    headers = {
        "Title": title,
        "Tags": tags,
        "Priority": priority,
    }
    try:
        resp = httpx.post(url, content=message.encode("utf-8"), headers=headers, timeout=5.0)
        if 200 <= resp.status_code < 300:
            return True
        logger.warning("ntfy returned non-2xx status %s", resp.status_code)
        return False
    except httpx.HTTPError as exc:
        logger.warning("ntfy request failed: %s", exc)
        return False


def check_and_notify_upcoming_blocks(
    session: Session,
    current_dt: datetime | None = None,
) -> int:
    """Notify once for each scheduled block starting within notify_minutes_before."""
    now = current_dt if current_dt is not None else now_in_tz()
    window_end = now + timedelta(minutes=settings.notify_minutes_before)

    candidates = session.exec(
        select(ScheduledBlock).where(
            ScheduledBlock.status == "scheduled",
            ScheduledBlock.notified_at == None,  # noqa: E711
            ScheduledBlock.start_dt >= now,
            ScheduledBlock.start_dt <= window_end,
        )
    ).all()

    sent_count = 0
    for blk in candidates:
        time_range = f"{blk.start_dt.strftime('%H:%M')}–{blk.end_dt.strftime('%H:%M')}"
        ok = send_ntfy_notification(
            title=f"Starting soon: {blk.title}",
            message=f"Scheduled for {time_range}",
            tags="alarm_clock",
        )
        if ok:
            blk.notified_at = now
            session.add(blk)
            sent_count += 1

    if sent_count:
        session.commit()
    return sent_count


def send_morning_briefing(
    session: Session,
    current_dt: datetime | None = None,
) -> bool:
    """Send at most one morning briefing per calendar date once morning_briefing_time is reached."""
    global _last_briefing_date
    now = current_dt if current_dt is not None else now_in_tz()
    today = now.date()

    if _last_briefing_date == today:
        return False

    briefing_time = time.fromisoformat(settings.morning_briefing_time)
    if now.time() < briefing_time:
        return False

    blocks = ensure_fixed_blocks_for_date(session, today)
    scheduled = [b for b in blocks if b.status == "scheduled"]
    if scheduled:
        lines = [f"• {b.start_dt.strftime('%H:%M')} {b.title}" for b in scheduled]
        body = f"{len(scheduled)} block(s) today:\n" + "\n".join(lines)
    else:
        body = "0 blocks scheduled today."

    ok = send_ntfy_notification(
        title=f"Morning Briefing ({today.strftime('%b %d')})",
        message=body,
        tags="sunrise",
    )
    if ok:
        _last_briefing_date = today
    return ok
