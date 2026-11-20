"""Persist family-head choices separately from imported policy values."""

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import FamilyHead, Policy, PolicyMetadata, new_id, now
from app.schemas import ChooseFamilyHeadRequest
from app.services import audit, existing_policies, lock_policies, policy_values


def head_details(policy, revision, *, automatic=False):
    return {"policy_number": policy.policy_number, "name": policy.policy_holder,
            "address": policy.address, "mobile": policy.mobile,
            "revision": revision, "automatic": automatic}


def attach_family_heads(session: Session, records: list[dict]) -> list[dict]:
    codes = {p["fc_code"] for p in records if p["fc_code"].strip()}
    heads = {}
    if codes:
        rows = session.execute(
            select(FamilyHead, Policy)
            .join(Policy, (FamilyHead.workspace_id == Policy.workspace_id)
                  & (FamilyHead.policy_number == Policy.policy_number))
            .join(PolicyMetadata, (PolicyMetadata.workspace_id == Policy.workspace_id)
                  & (PolicyMetadata.policy_number == Policy.policy_number))
            .where(FamilyHead.f_code == PolicyMetadata.fc_code, FamilyHead.f_code.in_(codes), PolicyMetadata.deleted_at.is_(None))
        )
        heads = {head.f_code: head_details(policy, head.revision) for head, policy in rows}
        # Count the complete active family across agencies, independently of
        # search, date ranges, pagination or the records currently displayed.
        unchosen = codes - heads.keys()
        if unchosen:
            singletons = (select(PolicyMetadata.fc_code)
                          .where(PolicyMetadata.fc_code.in_(unchosen), PolicyMetadata.deleted_at.is_(None))
                          .group_by(PolicyMetadata.fc_code).having(func.count() == 1))
            rows = session.execute(
                select(PolicyMetadata.fc_code, Policy).join(Policy)
                .where(PolicyMetadata.fc_code.in_(singletons), PolicyMetadata.deleted_at.is_(None)))
            heads.update({code: head_details(policy, None, automatic=True) for code, policy in rows})
    for record in records:
        head = heads.get(record["fc_code"])
        record["family_head"] = head
        record["family_role"] = (
            "head" if head["policy_number"] == record["values"]["policy_number"] else "member"
        ) if head else None
    return records


def choose_family_head(session: Session, body: ChooseFamilyHeadRequest, actor: str) -> dict:
    lock_policies(session, [body.policy_number])
    policy, metadata = existing_policies(session, [body.policy_number]).get(body.policy_number, (None, None))
    if policy is None:
        raise HTTPException(404, "Policy not found")
    if (metadata.deleted_at is not None or metadata.version != body.expected_version
            or metadata.fc_code != body.expected_fc_code):
        raise HTTPException(409, "Policy has changed; refresh and choose the family head again")
    if not metadata.fc_code.strip():
        raise HTTPException(422, "Assign an FC Code before choosing a family head")
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                    {"key": f"family-head:{policy.workspace_id}:{metadata.fc_code}"})
    current = session.scalar(select(FamilyHead).where(FamilyHead.f_code == metadata.fc_code).with_for_update()
                             .execution_options(populate_existing=True))
    if (current.revision if current else None) != body.expected_head_revision:
        raise HTTPException(409, "Family head has changed; refresh and review the family again")
    if current and current.policy_number == policy.policy_number:
        return {"fc_code": metadata.fc_code, **head_details(policy, current.revision)}
    previous = current.policy_number if current else None
    if current is None:
        current = FamilyHead(f_code=metadata.fc_code, policy_number=policy.policy_number, chosen_by=actor)
        session.add(current)
    current.policy_number = policy.policy_number
    current.revision = new_id()
    current.chosen_at = now()
    current.chosen_by = actor
    values = {**policy_values(policy), "fc_code": metadata.fc_code}
    audit(session, policy.policy_number, "choose_family_head", actor,
          {**values, "family_head_policy_number": previous},
          {**values, "family_head_policy_number": policy.policy_number})
    result = {"fc_code": metadata.fc_code, **head_details(policy, current.revision)}
    session.commit()
    return result
