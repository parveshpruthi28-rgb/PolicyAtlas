"""Register search over source text and today's calculated business status."""

import re

from sqlalchemy import false, func, or_, select, text
from sqlalchemy.orm import Session

from app import policy_status
from app.models import Policy, PolicyMetadata
from app.policy_status import STATUS_LABELS, calculate_status


def normalize_status_search(value: str) -> str:
    return re.sub(r"[\s_-]+", " ", value).strip().casefold()


def phone_search(search: str):
    predicate = Policy.mobile.icontains(search, autoescape=True)
    number = re.sub(r"[\s()\-]", "", search)
    if number and any(char.isdigit() for char in number):
        predicate = predicate | func.regexp_replace(
            Policy.mobile, r"[\s()\-]", "", "g"
        ).icontains(number, autoescape=True)
    return predicate


def policy_lookup_predicates(search: str) -> dict:
    """Shared single-field lookup for transfers and family-head candidates."""
    return {
        "policy_holder": Policy.policy_holder.icontains(search, autoescape=True),
        "policy_number": Policy.policy_number.icontains(search, autoescape=True),
        "fc_code": PolicyMetadata.fc_code.icontains(search, autoescape=True),
        "mobile": phone_search(search),
    }


def register_search(session: Session, search: str):
    query = normalize_status_search(search)
    codes = {code for code, label in STATUS_LABELS.items()
             if query and (query in normalize_status_search(label) or query in normalize_status_search(code))}
    matching = []
    if codes:
        # Status matching scans source dates before counting/fetching the page.
        # Keep those reads in one snapshot during concurrent imports or edits.
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        session.execute(text("SET TRANSACTION READ ONLY"))
        today = policy_status.current_date()
        # Use the same date for search matching and response serialization.
        session.info["policy_status_date"] = today
        rows = session.execute(select(
            Policy.policy_number, Policy.commencement_date, Policy.term, Policy.ppt,
            Policy.fup_date, PolicyMetadata.manual_status,
        ).join(PolicyMetadata)).mappings()
        matching = [row["policy_number"] for row in rows
                    if calculate_status(row, row["manual_status"], today=today)["status"] in codes]
    return or_(
        Policy.policy_number.icontains(search, autoescape=True),
        Policy.policy_holder.icontains(search, autoescape=True),
        Policy.mobile.icontains(search, autoescape=True),
        Policy.f_code.icontains(search, autoescape=True),
        PolicyMetadata.fc_code.icontains(search, autoescape=True),
        Policy.policy_number.in_(matching) if matching else false(),
    )
