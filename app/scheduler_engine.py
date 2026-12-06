from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from app.config import settings
from app.models import Category, ScheduledBlock, Task
from app.seed import ensure_fixed_blocks_for_date

DAY_START_TIME = time(6, 0)
DAY_END_TIME = time(22, 0)
BUFFER_MINUTES = 5

WINDOW_BOUNDS: dict[str, tuple[time, time]] = {
    "morning": (time(6, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(18, 0)),
    "evening": (time(18, 0), time(22, 0)),
}


@dataclass
class AutoScheduleResult:
    """Summary of an auto-schedule run for a single day."""

    scheduled_blocks: list[ScheduledBlock]
    overflow_tasks: list[Task]


def now_in_tz() -> datetime:
    """Return naive current datetime in the configured timezone."""
    return datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None)


def round_up_5min(dt: datetime) -> datetime:
    """Round a datetime up to the next 5-minute boundary."""
    clean = dt.replace(second=0, microsecond=0)
    if dt.second > 0 or dt.microsecond > 0:
        clean += timedelta(minutes=1)
    remainder = clean.minute % 5
    if remainder != 0:
        clean += timedelta(minutes=5 - remainder)
    return clean


def _compute_free_windows(
    cursor_start: datetime,
    day_end: datetime,
    occupied: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Compute available [start, end] windows respecting a 5-minute buffer around occupied blocks."""
    if cursor_start >= day_end:
        return []

    buffer_delta = timedelta(minutes=BUFFER_MINUTES)
    sorted_occ = sorted(occupied, key=lambda pair: pair[0])

    free: list[tuple[datetime, datetime]] = []
    pointer = cursor_start

    for occ_start, occ_end in sorted_occ:
        buffered_start = occ_start - buffer_delta
        buffered_end = occ_end + buffer_delta
        if buffered_start > pointer:
            free.append((pointer, min(buffered_start, day_end)))
        if buffered_end > pointer:
            pointer = buffered_end
        if pointer >= day_end:
            break

    if pointer < day_end:
        free.append((pointer, day_end))

    return [(s, e) for s, e in free if e > s]


def _find_slot_in_windows(
    windows: list[tuple[datetime, datetime]],
    duration: timedelta,
    bound_start: datetime | None = None,
    bound_end: datetime | None = None,
) -> tuple[datetime, datetime] | None:
    """Return the earliest [start, start + duration] fitting inside windows and optional bounds."""
    for win_start, win_end in windows:
        s = max(win_start, bound_start) if bound_start is not None else win_start
        e = min(win_end, bound_end) if bound_end is not None else win_end
        if e - s >= duration:
            return (s, s + duration)
    return None


def auto_schedule_day(
    session: Session,
    target_date: date,
    current_dt: datetime | None = None,
) -> AutoScheduleResult:
    """Materialize fixed blocks and pack pending tasks into free windows for target_date."""
    ensure_fixed_blocks_for_date(session, target_date)

    now = current_dt if current_dt is not None else now_in_tz()
    day_start = datetime.combine(target_date, DAY_START_TIME)
    day_end = datetime.combine(target_date, DAY_END_TIME)

    if target_date < now.date():
        return AutoScheduleResult(scheduled_blocks=[], overflow_tasks=[])

    cursor_start = max(day_start, round_up_5min(now)) if target_date == now.date() else day_start

    existing_blocks = list(
        session.exec(
            select(ScheduledBlock)
            .where(ScheduledBlock.schedule_date == target_date)
            .order_by(ScheduledBlock.start_dt)  # type: ignore[arg-type]
        ).all()
    )

    # Remove only unstarted flexible blocks starting at or after cursor_start
    kept_blocks: list[ScheduledBlock] = []
    for blk in existing_blocks:
        if blk.task_id is not None and blk.status == "scheduled" and blk.start_dt >= cursor_start:
            task = session.get(Task, blk.task_id)
            if task is not None and task.status == "scheduled":
                task.status = "pending"
                session.add(task)
            session.delete(blk)
        else:
            kept_blocks.append(blk)
    session.flush()

    occupied = [(b.start_dt, b.end_dt) for b in kept_blocks]

    # Compute category daily target deficits from kept scheduled/done blocks
    categories = {c.id: c for c in session.exec(select(Category)).all() if c.id is not None}
    scheduled_minutes_by_cat: dict[int, int] = {}
    for blk in kept_blocks:
        if blk.status in {"scheduled", "done"}:
            mins = int((blk.end_dt - blk.start_dt).total_seconds() // 60)
            scheduled_minutes_by_cat[blk.category_id] = (
                scheduled_minutes_by_cat.get(blk.category_id, 0) + mins
            )

    deficits: dict[int, int] = {
        cat_id: max(0, cat.daily_target_minutes - scheduled_minutes_by_cat.get(cat_id, 0))
        for cat_id, cat in categories.items()
    }

    pending_tasks = list(session.exec(select(Task).where(Task.status == "pending")).all())
    pending_tasks.sort(
        key=lambda t: (
            -t.priority,
            t.due_date or date.max,
            -deficits.get(t.category_id, 0),
            t.created_at,
        )
    )

    created_blocks: list[ScheduledBlock] = []
    overflow_tasks: list[Task] = []

    for task in pending_tasks:
        free_windows = _compute_free_windows(cursor_start, day_end, occupied)
        duration = timedelta(minutes=task.duration_minutes)

        chosen_slot: tuple[datetime, datetime] | None = None
        if task.preferred_window in WINDOW_BOUNDS:
            w_start_t, w_end_t = WINDOW_BOUNDS[task.preferred_window]
            chosen_slot = _find_slot_in_windows(
                free_windows,
                duration,
                datetime.combine(target_date, w_start_t),
                datetime.combine(target_date, w_end_t),
            )

        if chosen_slot is None:
            chosen_slot = _find_slot_in_windows(free_windows, duration)

        if chosen_slot is None:
            overflow_tasks.append(task)
            continue

        slot_start, slot_end = chosen_slot
        new_block = ScheduledBlock(
            schedule_date=target_date,
            title=task.title,
            category_id=task.category_id,
            task_id=task.id,
            start_dt=slot_start,
            end_dt=slot_end,
            status="scheduled",
        )
        session.add(new_block)
        task.status = "scheduled"
        session.add(task)

        occupied.append((slot_start, slot_end))
        created_blocks.append(new_block)

    session.commit()
    for blk in created_blocks:
        session.refresh(blk)

    return AutoScheduleResult(scheduled_blocks=created_blocks, overflow_tasks=overflow_tasks)
