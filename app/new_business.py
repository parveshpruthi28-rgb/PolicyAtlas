"""Policies grouped by their saved commencement financial year (April–March)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.due_list import due_policies


def current_year() -> int:
    today = datetime.now(ZoneInfo("Asia/Kolkata"))
    return today.year if today.month >= 4 else today.year - 1


def new_business_policies(
    session: Session,
    *,
    year: int | None = None,
    sort_by: str = "commencement_date",
    **filters,
) -> dict:
    selected = current_year() if year is None else year
    result = due_policies(
        session,
        start=date(selected, 4, 1),
        end=date(selected + 1, 3, 31),
        date_field="commencement_date",
        sort_by=sort_by,
        **filters,
    )
    return {"year": selected, **result}
