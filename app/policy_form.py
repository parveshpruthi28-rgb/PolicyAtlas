"""Read-only member suggestions for manually adding a policy."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Policy, PolicyMetadata

MEMBER_FIELDS = ("policy_holder", "date_of_birth", "mobile", "address", "email")


def family_members(session: Session, *, fc_code: str, offset: int, limit: int) -> dict:
    if not fc_code.strip():
        return {"total": 0, "offset": offset, "limit": limit, "items": []}
    # Identical member/contact snapshots across several policies appear once.
    # Conflicting contacts remain separate choices, identified by source policy.
    columns = [getattr(Policy, field) for field in MEMBER_FIELDS]
    members = (
        select(*columns, func.min(Policy.policy_number).label("policy_number"),
               func.count().label("policy_count"))
        .join(PolicyMetadata)
        .where(PolicyMetadata.fc_code == fc_code.upper(), PolicyMetadata.deleted_at.is_(None))
        .group_by(*columns).subquery()
    )
    total = session.scalar(select(func.count()).select_from(members))
    rows = session.execute(
        select(members).order_by(func.lower(members.c.policy_holder), members.c.policy_number)
        .offset(offset).limit(limit)
    ).mappings()
    return {"total": total, "offset": offset, "limit": limit, "items": [dict(row) for row in rows]}
