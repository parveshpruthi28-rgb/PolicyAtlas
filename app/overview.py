"""Workspace card counts without fetching policies or family-head details."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import policy_status
from app.agencies import agency_predicate
from app.models import Policy, PolicyMetadata, UploadedFile
from app.policy_dates import parse_policy_date


def workspace_overview(session: Session, *, agent_code=None, without_agent_code=False) -> dict:
    today = policy_status.current_date()
    result = {"records": 0, "all": 0, "active": 0, "due": 0, "files": 0}
    # Source dates can be invalid. Reuse the established status/date rules, but
    # transfer only the six fields needed rather than full policy objects.
    candidates = session.execute(
        select(Policy.commencement_date, Policy.term, Policy.ppt, Policy.fup_date,
               PolicyMetadata.manual_status, PolicyMetadata.deleted_at)
        .join(PolicyMetadata)
        .where(agency_predicate(agent_code, without_agent_code))
        .execution_options(yield_per=1000)
    ).mappings()
    for row in candidates:
        result["all"] += 1
        if row["deleted_at"] is not None:
            continue
        result["records"] += 1
        status = policy_status.calculate_status(row, row["manual_status"], today=today)["status"]
        result["active"] += status == "active"
        fup = parse_policy_date(row["fup_date"])
        if status in {"active", "lapsed"} and fup and (fup.year, fup.month) == (today.year, today.month):
            result["due"] += 1
    # Upload history is workspace-wide, as before, even when an agency is selected.
    result["files"] = session.scalar(select(func.count()).select_from(UploadedFile))
    return result
