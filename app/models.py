from datetime import UTC, date, datetime, time

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Return naive UTC timestamp for storage."""
    return datetime.now(UTC).replace(tzinfo=None)


class Category(SQLModel, table=True):
    """Life area category such as Home-Office Work, Skill Studies, Percussion, or Domestic."""

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    color: str = "#2563eb"
    icon: str = "📌"
    daily_target_minutes: int = 0


class FixedBlock(SQLModel, table=True):
    """Recurring weekday or one-off fixed time commitment."""

    id: int | None = Field(default=None, primary_key=True)
    title: str
    category_id: int = Field(foreign_key="category.id")
    day_of_week: int | None = Field(default=None, index=True)  # 0=Mon .. 6=Sun
    specific_date: date | None = Field(default=None, index=True)
    start_time: time
    end_time: time
    is_active: bool = True


class Task(SQLModel, table=True):
    """Flexible task to be auto-scheduled into free windows."""

    id: int | None = Field(default=None, primary_key=True)
    title: str
    category_id: int = Field(foreign_key="category.id")
    duration_minutes: int
    priority: int = Field(default=2)  # 1=low, 2=medium, 3=high
    due_date: date | None = Field(default=None, index=True)
    preferred_window: str = Field(default="any")  # any | morning | afternoon | evening
    status: str = Field(default="pending", index=True)  # pending | scheduled | done
    created_at: datetime = Field(default_factory=utcnow)


class ScheduledBlock(SQLModel, table=True):
    """Concrete scheduled block on a specific calendar date."""

    id: int | None = Field(default=None, primary_key=True)
    schedule_date: date = Field(index=True)
    title: str
    category_id: int = Field(foreign_key="category.id")
    fixed_block_id: int | None = Field(default=None, foreign_key="fixedblock.id")
    task_id: int | None = Field(default=None, foreign_key="task.id")
    start_dt: datetime
    end_dt: datetime
    status: str = Field(default="scheduled")  # scheduled | done | skipped
    notified_at: datetime | None = None
