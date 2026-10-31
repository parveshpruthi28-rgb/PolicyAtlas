"""Policies grouped by their saved commencement calendar year."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.due_list import due_policies


def current_year() -> int:
    return datetime.now(ZoneInfo("Asia/Kolkata")).year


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
        start=date(selected, 1, 1),
        end=date(selected, 12, 31),
        date_field="commencement_date",
        sort_by=sort_by,
        **filters,
    )
    return {"year": selected, **result}
