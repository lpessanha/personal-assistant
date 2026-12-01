from datetime import date, datetime, time

from sqlmodel import Session, select

from app.models import Category, FixedBlock, ScheduledBlock

DEFAULT_CATEGORIES = [
    {
        "name": "Home-Office Work",
        "color": "#2563eb",
        "icon": "💼",
        "daily_target_minutes": 480,
    },
    {
        "name": "Skill Studies",
        "color": "#7c3aed",
        "icon": "📚",
        "daily_target_minutes": 60,
    },
    {
        "name": "Percussion",
        "color": "#d97706",
        "icon": "🥁",
        "daily_target_minutes": 45,
    },
    {
        "name": "Domestic",
        "color": "#059669",
        "icon": "🏠",
        "daily_target_minutes": 30,
    },
]


def seed_defaults(session: Session) -> None:
    """Idempotently seed default categories and weekday home-office fixed blocks."""
    existing_categories = session.exec(select(Category)).all()
    if not existing_categories:
        for cat_data in DEFAULT_CATEGORIES:
            session.add(Category(**cat_data))
        session.commit()

    existing_fixed = session.exec(select(FixedBlock)).all()
    if not existing_fixed:
        work_cat = session.exec(select(Category).where(Category.name == "Home-Office Work")).first()
        domestic_cat = session.exec(select(Category).where(Category.name == "Domestic")).first()
        if work_cat and work_cat.id is not None:
            for weekday in range(5):  # Monday..Friday
                session.add(
                    FixedBlock(
                        title="Morning Deep Work",
                        category_id=work_cat.id,
                        day_of_week=weekday,
                        start_time=time(9, 0),
                        end_time=time(12, 0),
                    )
                )
                if domestic_cat and domestic_cat.id is not None:
                    session.add(
                        FixedBlock(
                            title="Lunch & Reset",
                            category_id=domestic_cat.id,
                            day_of_week=weekday,
                            start_time=time(12, 0),
                            end_time=time(13, 0),
                        )
                    )
                session.add(
                    FixedBlock(
                        title="Afternoon Home-Office",
                        category_id=work_cat.id,
                        day_of_week=weekday,
                        start_time=time(13, 0),
                        end_time=time(17, 0),
                    )
                )
            session.commit()


def ensure_fixed_blocks_for_date(session: Session, target_date: date) -> list[ScheduledBlock]:
    """Materialize active fixed blocks for target_date and return the day's blocks."""
    weekday = target_date.weekday()
    fixed_blocks = session.exec(
        select(FixedBlock).where(
            FixedBlock.is_active == True,  # noqa: E712
            (FixedBlock.day_of_week == weekday) | (FixedBlock.specific_date == target_date),
        )
    ).all()

    existing_blocks = session.exec(
        select(ScheduledBlock).where(ScheduledBlock.schedule_date == target_date)
    ).all()
    existing_fixed_ids = {b.fixed_block_id for b in existing_blocks if b.fixed_block_id is not None}

    added = False
    for fb in fixed_blocks:
        if fb.id is not None and fb.id not in existing_fixed_ids:
            session.add(
                ScheduledBlock(
                    schedule_date=target_date,
                    title=fb.title,
                    category_id=fb.category_id,
                    fixed_block_id=fb.id,
                    start_dt=datetime.combine(target_date, fb.start_time),
                    end_dt=datetime.combine(target_date, fb.end_time),
                    status="scheduled",
                )
            )
            added = True

    if added:
        session.commit()

    return list(
        session.exec(
            select(ScheduledBlock)
            .where(ScheduledBlock.schedule_date == target_date)
            .order_by(ScheduledBlock.start_dt)  # type: ignore[arg-type]
        ).all()
    )
