"""Read-only lapsation cohorts based on complete historical FUP months."""

from calendar import monthrange
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.agencies import agency_predicate
from app.due_list import due_policies
from app.models import Policy, PolicyMetadata


def current_date() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def target_month(months_ago: int, today: date) -> tuple[date, date]:
    if not 6 <= months_ago <= 1200:
        raise HTTPException(422, "Choose a lapse period between 6 and 1200 months")
    year, month = divmod(today.year * 12 + today.month - 1 - months_ago, 12)
    if year < 1:
        raise HTTPException(422, "The selected lapse period is earlier than the supported calendar")
    month += 1
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def lapsation_policies(
    session: Session, *, months_ago: int = 6, include_earlier: bool = False, **filters,
) -> dict:
    today = current_date()
    start, end = target_month(months_ago, today)
    # Status filtering, totals and the returned page must use one date/snapshot.
    session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    session.execute(text("SET TRANSACTION READ ONLY"))
    session.info["policy_status_date"] = today
    result = due_policies(session, start=date.min if include_earlier else start, end=end,
                          allowed_statuses=frozenset({"lapsed"}), status_as_of=today, **filters)
    return {**result, "as_of": today.isoformat(), "months_ago": months_ago,
            "include_earlier": include_earlier,
            "target_month_from": start.isoformat(), "target_month_to": end.isoformat()}


def payment_modes(session: Session, *, agent_code=None, without_agent_code=False, include_archived=False):
    query = select(Policy.mode).join(PolicyMetadata).where(agency_predicate(agent_code, without_agent_code))
    if not include_archived:
        query = query.where(PolicyMetadata.deleted_at.is_(None))
    return {"items": [mode for mode in session.scalars(query.distinct().order_by(Policy.mode)) if mode.strip()]}
