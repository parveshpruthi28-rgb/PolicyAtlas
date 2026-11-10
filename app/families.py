import re
from decimal import Decimal, localcontext

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session

from app.agencies import agency_predicate
from app.family_heads import attach_family_heads
from app.models import Policy, PolicyMetadata
from app.schemas import POLICY_FIELDS
from app.services import policy_response


def premium_summary(policies: list[dict]) -> dict:
    """Sum display amounts without modifying source text or rounding fractions."""
    total = Decimal(0)
    unavailable = 0
    # Source fields allow 10,000 characters, including fractional digits.
    with localcontext() as context:
        context.prec = 20100
        for policy in policies:
            text = policy["values"]["total_premium"].strip()
            # Plain numbers, or standard Western/Indian comma grouping only.
            if not re.fullmatch(
                r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]+)?",
                text,
            ):
                unavailable += 1
                continue
            total += Decimal(text.replace(",", ""))
    amount = format(total, "f")
    integer, _, fraction = amount.partition(".")
    return {"total_premium": integer + "." + fraction.ljust(2, "0"),
            "premium_unavailable_count": unavailable}


def family_search(
    session: Session, *, search: str, include_archived: bool, offset: int, limit: int,
    agent_code: str | None = None, without_agent_code: bool = False,
    name: str = "", policy_number: str = "", fc_code: str = "", head_candidates: bool = False,
) -> dict:
    search = search.strip()
    family_id = literal("family:") + PolicyMetadata.fc_code
    visible = literal(True) if include_archived else PolicyMetadata.deleted_at.is_(None)
    agency = agency_predicate(agent_code, without_agent_code)
    predicates = {
        field: getattr(Policy, field).icontains(search, autoescape=True)
        for field in POLICY_FIELDS
    } if search else {}
    if search:
        predicates["fc_code"] = PolicyMetadata.fc_code.icontains(search, autoescape=True)
    phone_query = re.sub(r"[\s()\-]", "", search)
    if phone_query and any(char.isdigit() for char in phone_query):
        predicates["mobile"] = predicates["mobile"] | func.regexp_replace(
            Policy.mobile, r"[\s()\-]", "", "g"
        ).icontains(phone_query, autoescape=True)

    matching_groups = select(family_id.label("family_id")).select_from(Policy).join(PolicyMetadata).where(visible, agency)
    if head_candidates:
        for field, value in (("policy_holder", name), ("policy_number", policy_number), ("fc_code", fc_code)):
            if value:
                matching_groups = matching_groups.where((PolicyMetadata.fc_code if field == "fc_code" else getattr(Policy, field)).icontains(value, autoescape=True))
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
        key: {"id": key, "fc_code": key[7:] if key.startswith("family:") else None,
              "policy_count": 0, "matching_policy_count": 0, "policies": []}
        for key in ids
    }
    if ids:
        # Pagination selects families first, so a page never splits a family or
        # hides relatives just because their individual rows did not match.
        rows = session.execute(
            select(Policy, PolicyMetadata, family_id, *predicates.values())
            .join(PolicyMetadata)
            .where(visible, agency, family_id.in_(ids))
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
    attach_family_heads(session, [record for group in groups.values() for record in group["policies"]])
    for group in groups.values():
        group["family_head"] = group["policies"][0].get("family_head") if group["policies"] else None
        group["policies"].sort(key=lambda p: p.get("family_role") != "head")
        group.update(premium_summary(group["policies"]))
    return {"total": total, "offset": offset, "limit": limit, "items": list(groups.values())}
