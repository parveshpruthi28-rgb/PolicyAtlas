import re

from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.orm import Session

from app.models import Policy, PolicyMetadata
from app.schemas import POLICY_FIELDS
from app.services import policy_response


def family_search(
    session: Session, *, search: str, include_archived: bool, offset: int, limit: int
) -> dict:
    search = search.strip()
    # Prefixes keep a real F Code distinct from a policy with no family code.
    # Nonblank codes are compared exactly; source text is never rewritten.
    family_id = case(
        (func.btrim(Policy.f_code, " \t\r\n") != "", literal("family:") + Policy.f_code),
        else_=literal("policy:") + Policy.policy_number,
    )
    visible = literal(True) if include_archived else PolicyMetadata.deleted_at.is_(None)
    predicates = {
        field: getattr(Policy, field).icontains(search, autoescape=True)
        for field in POLICY_FIELDS
    } if search else {}
    phone_query = re.sub(r"[\s()\-]", "", search)
    if phone_query and any(char.isdigit() for char in phone_query):
        predicates["mobile"] = predicates["mobile"] | func.regexp_replace(
            Policy.mobile, r"[\s()\-]", "", "g"
        ).icontains(phone_query, autoescape=True)

    matching_groups = select(family_id.label("family_id")).join(PolicyMetadata).where(visible)
    if predicates:
        matching_groups = matching_groups.where(or_(*predicates.values()))
    matching_groups = matching_groups.distinct().subquery()
    total = session.scalar(select(func.count()).select_from(matching_groups))
    ids = session.scalars(
        select(matching_groups.c.family_id)
        .order_by(matching_groups.c.family_id)
        .offset(offset).limit(limit)
    ).all()
    groups = {
        key: {"id": key, "f_code": key[7:] if key.startswith("family:") else None,
              "policy_count": 0, "matching_policy_count": 0, "policies": []}
        for key in ids
    }
    if ids:
        # Pagination selects families first, so a page never splits a family or
        # hides relatives just because their individual rows did not match.
        rows = session.execute(
            select(Policy, PolicyMetadata, family_id, *predicates.values())
            .join(PolicyMetadata)
            .where(visible, family_id.in_(ids))
            .order_by(family_id, func.lower(Policy.policy_holder), Policy.policy_number)
        )
        for policy, metadata, key, *matched in rows:
            matched_fields = [field for field, value in zip(predicates, matched, strict=True) if value]
            group = groups[key]
            group["policies"].append({
                **policy_response(policy, metadata),
                "matches_search": bool(matched_fields),
                "matched_fields": matched_fields,
            })
            group["policy_count"] += 1
            group["matching_policy_count"] += bool(matched_fields)
    return {"total": total, "offset": offset, "limit": limit, "items": list(groups.values())}
