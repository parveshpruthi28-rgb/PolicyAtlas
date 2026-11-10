"""Read-only due-list filtering while retaining original FUP text."""

from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import policy_status
from app.agencies import agency_predicate
from app.family_heads import attach_family_heads
from app.models import Policy, PolicyMetadata
from app.policy_dates import parse_policy_date
from app.policy_status import calculate_status
from app.services import policy_response


def current_month() -> tuple[date, date]:
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    return today.replace(day=1), today.replace(day=monthrange(today.year, today.month)[1])


def maximum_end_date(start: date) -> date:
    """Three calendar months, with both selected dates included."""
    year, month = divmod(start.year * 12 + start.month - 1 + 3, 12)
    month += 1
    if year > date.max.year:
        return date.max
    return start.replace(
        year=year, month=month, day=min(start.day, monthrange(year, month)[1])
    ) - timedelta(days=1)


def due_range(start: date | None, end: date | None) -> tuple[date, date]:
    if start is None and end is None:
        return current_month()
    if start is None or end is None:
        raise HTTPException(422, "Choose both a start date and an end date")
    if end < start:
        raise HTTPException(422, "End date must be on or after start date")
    if end > maximum_end_date(start):
        raise HTTPException(422, "Date range cannot exceed three calendar months")
    return start, end


def due_list_options(
    date_from: date | None = None,
    date_to: date | None = None,
    search: str = Query("", max_length=200),
    mode: str | None = None,
    agent_code: str | None = Query(None, max_length=10000),
    without_agent_code: bool = False,
    include_archived: bool = False,
    commission_source: Literal["created", "updated", "any"] | None = None,
    sort_by: Literal["fup_date", "policy_number", "policy_holder"] = "fup_date",
    descending: bool = False,
) -> dict:
    start, end = due_range(date_from, date_to)
    return {
        "start": start,
        "end": end,
        "search": search,
        "mode": mode,
        "agent_code": agent_code,
        "without_agent_code": without_agent_code,
        "include_archived": include_archived,
        "commission_source": commission_source,
        "sort_by": sort_by,
        "descending": descending,
    }


def due_policies(
    session: Session,
    *,
    start: date,
    end: date,
    offset: int,
    limit: int | None,
    search: str = "",
    mode: str | None = None,
    include_archived: bool = False,
    commission_source: str | None = None,
    agent_code: str | None = None,
    without_agent_code: bool = False,
    sort_by: str = "fup_date",
    descending: bool = False,
    date_field: Literal["fup_date", "commencement_date"] = "fup_date",
    allowed_statuses: frozenset[str] | None = None,
    status_as_of: date | None = None,
) -> dict:
    if allowed_statuses is not None:
        status_as_of = status_as_of or policy_status.current_date()
        session.info["policy_status_date"] = status_as_of
    predicates = [agency_predicate(agent_code, without_agent_code)]
    if not include_archived:
        predicates.append(PolicyMetadata.deleted_at.is_(None))
    if search:
        predicates.append(
            Policy.policy_number.icontains(search, autoescape=True)
            | Policy.policy_holder.icontains(search, autoescape=True)
            | Policy.mobile.contains(search, autoescape=True)
            | PolicyMetadata.fc_code.icontains(search, autoescape=True)
        )
    if mode is not None:
        predicates.append(Policy.mode == mode)
    if commission_source == "created":
        predicates.append(PolicyMetadata.created_from_commission_bill == "yes")
    elif commission_source == "updated":
        predicates.append(PolicyMetadata.updated_from_commission_bill == "yes")
    elif commission_source == "any":
        predicates.append(
            (PolicyMetadata.created_from_commission_bill == "yes")
            | (PolicyMetadata.updated_from_commission_bill == "yes")
        )

    # Existing date fields are arbitrary source text. Read only IDs/dates to
    # recognize valid dates safely; invalid PostgreSQL date casts would abort
    # the whole query. Full policy values are fetched only for the selected page.
    candidate_fields = [Policy.policy_number, getattr(Policy, date_field)]
    if allowed_statuses is not None:
        candidate_fields.extend([Policy.commencement_date, Policy.term, Policy.ppt, PolicyMetadata.manual_status])
    candidates = session.execute(
        select(*candidate_fields)
        .join(PolicyMetadata)
        .where(*predicates)
    )
    matching = {}
    unavailable = 0
    for row in candidates.mappings():
        parsed = parse_policy_date(row[date_field])
        if parsed is None:
            unavailable += 1
        elif start <= parsed <= end and (
            allowed_statuses is None
            or calculate_status(row, row["manual_status"], today=status_as_of)["status"] in allowed_statuses
        ):
            matching[row["policy_number"]] = parsed

    items = []
    if matching:
        query = select(Policy, PolicyMetadata).join(PolicyMetadata).where(*predicates)
        if sort_by == date_field:
            # Stable policy-number tie-breaker, also for descending dates.
            ordered = sorted(sorted(matching), key=matching.__getitem__, reverse=descending)
            page = ordered[offset:] if limit is None else ordered[offset : offset + limit]
            rows = (
                session.execute(query.where(Policy.policy_number.in_(page))).all() if page else []
            )
            by_number = {
                policy.policy_number: policy_response(policy, metadata) for policy, metadata in rows
            }
            items = [by_number[number] for number in page if number in by_number]
        else:
            column = getattr(Policy, sort_by)
            rows = session.execute(
                query.where(Policy.policy_number.in_(matching))
                .order_by(column.desc() if descending else column.asc(), Policy.policy_number)
                .offset(offset)
                .limit(limit)
            )
            items = [policy_response(policy, metadata) for policy, metadata in rows]
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "total": len(matching),
        "offset": offset,
        "limit": limit,
        "items": attach_family_heads(session, items),
        "unavailable_fup_count"
        if date_field == "fup_date"
        else "unavailable_commencement_count": unavailable,
    }


def due_list_policies(session: Session, **filters) -> dict:
    """Due List, its families and downloads all use the same eligible statuses."""
    session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    session.execute(text("SET TRANSACTION READ ONLY"))
    return due_policies(session, allowed_statuses=frozenset({"active", "lapsed"}), **filters)
