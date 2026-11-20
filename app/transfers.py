"""Reviewed FC family transfers and legacy imported F Code edits."""

from fastapi import HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.models import FamilyHead, Policy, PolicyMetadata, now
from app.policy_search import policy_lookup_predicates
from app.schemas import FCCodeTransferRequest, FCodeTransferRequest
from app.services import audit, existing_policies, lock_policies, policy_response, policy_values


def transfer_candidates(
    session: Session, *, name: str, policy_number: str, f_code: str | None,
    without_fcode: bool, offset: int, limit: int,
) -> dict:
    if without_fcode and f_code:
        raise HTTPException(422, "Choose an F Code filter or policies without a code, not both")
    query = select(Policy, PolicyMetadata).join(PolicyMetadata).where(PolicyMetadata.deleted_at.is_(None))
    if name:
        query = query.where(Policy.policy_holder.icontains(name, autoescape=True))
    if policy_number:
        query = query.where(Policy.policy_number.icontains(policy_number, autoescape=True))
    if f_code is not None:
        query = query.where(Policy.f_code == f_code)
    if without_fcode:
        query = query.where(func.btrim(Policy.f_code, " \t\r\n") == "")
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.execute(query.order_by(Policy.policy_holder, Policy.policy_number).offset(offset).limit(limit))
    return {"total": total, "offset": offset, "limit": limit,
            "items": [policy_response(policy, metadata) for policy, metadata in rows]}


def transfer_fcode(session: Session, body: FCodeTransferRequest, actor: str) -> dict:
    numbers = [item.policy_number for item in body.policies]
    if len(set(numbers)) != len(numbers):
        raise HTTPException(422, "Select each policy only once")
    selections = [*body.policies, *([body.destination_policy] if body.destination_policy else [])]
    lock_policies(session, [item.policy_number for item in selections])
    existing = existing_policies(session, [item.policy_number for item in selections])
    # Validate every source and the optional destination anchor before writing.
    # Existing codes and versions form the user's reviewed snapshot.
    for item in selections:
        policy, metadata = existing.get(item.policy_number, (None, None))
        if policy is None:
            raise HTTPException(404, {"message": "A selected policy no longer exists", "policy_number": item.policy_number})
        if metadata.deleted_at is not None:
            raise HTTPException(409, {"message": "A selected policy is archived; refresh the transfer", "policy_number": item.policy_number})
        if metadata.version != item.expected_version or policy.f_code != item.expected_f_code:
            raise HTTPException(409, {"message": "A selected policy has changed; refresh and review the transfer", "policy_number": item.policy_number})
    if body.destination_policy:
        destination, _ = existing[body.destination_policy.policy_number]
        if destination.f_code != body.destination_f_code:
            raise HTTPException(409, "Destination family has changed; select the destination again")
    result = {"destination_f_code": body.destination_f_code, "updated": 0, "unchanged": 0, "policies": []}
    for item in body.policies:
        policy, metadata = existing[item.policy_number]
        before = policy_values(policy)
        if policy.f_code != body.destination_f_code:
            policy.f_code = body.destination_f_code
            metadata.version += 1
            metadata.updated_at = now()
            audit(session, policy.policy_number, "fcode_transfer", actor, before, policy_values(policy))
            result["updated"] += 1
        else:
            result["unchanged"] += 1
        result["policies"].append({"policy_number": policy.policy_number,
            "from_f_code": before["f_code"], "to_f_code": policy.f_code, "version": metadata.version})
    session.commit()
    return result


def fc_transfer_candidates(
    session: Session, *, name: str, policy_number: str, fc_code: str | None,
    offset: int, limit: int, search: str = "",
) -> dict:
    query = select(Policy, PolicyMetadata).join(PolicyMetadata).where(PolicyMetadata.deleted_at.is_(None))
    if search := search.strip():
        query = query.where(or_(*policy_lookup_predicates(search).values()))
    if name:
        query = query.where(Policy.policy_holder.icontains(name, autoescape=True))
    if policy_number:
        query = query.where(Policy.policy_number.icontains(policy_number, autoescape=True))
    if fc_code is not None:
        query = query.where(PolicyMetadata.fc_code == fc_code.upper())
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.execute(query.order_by(Policy.policy_holder, Policy.policy_number).offset(offset).limit(limit))
    return {"total": total, "offset": offset, "limit": limit,
            "items": [policy_response(policy, metadata) for policy, metadata in rows]}


def transfer_fc_code(session: Session, body: FCCodeTransferRequest, actor: str) -> dict:
    numbers = [item.policy_number for item in body.policies]
    if len(set(numbers)) != len(numbers):
        raise HTTPException(422, "Select each policy only once")
    selections = [*body.policies, *([body.destination_policy] if body.destination_policy else [])]
    lock_policies(session, [item.policy_number for item in selections])
    existing = existing_policies(session, [item.policy_number for item in selections])
    # Validate every source and the optional destination anchor before writing.
    # Existing codes and versions form the user's reviewed snapshot.
    for item in selections:
        policy, metadata = existing.get(item.policy_number, (None, None))
        if policy is None:
            raise HTTPException(404, {"message": "A selected policy no longer exists", "policy_number": item.policy_number})
        if metadata.deleted_at is not None:
            raise HTTPException(409, {"message": "A selected policy is archived; refresh the transfer", "policy_number": item.policy_number})
        if metadata.version != item.expected_version or metadata.fc_code != item.expected_fc_code:
            raise HTTPException(409, {"message": "A selected policy has changed; refresh and review the transfer", "policy_number": item.policy_number})
    if body.destination_policy:
        destination, destination_metadata = existing[body.destination_policy.policy_number]
        if destination_metadata.fc_code != body.destination_fc_code:
            raise HTTPException(409, "Destination family has changed; select the destination again")
        # A singleton's automatic head disappears as soon as another policy joins.
        # Persist the reviewed destination so it remains the head of the family,
        # while respecting an existing explicit head (even if a member was picked).
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                        {"key": f"family-head:{destination.workspace_id}:{body.destination_fc_code}"})
        head = session.scalar(select(FamilyHead).where(FamilyHead.f_code == body.destination_fc_code)
                              .with_for_update().execution_options(populate_existing=True))
        if head is None:
            session.add(FamilyHead(f_code=body.destination_fc_code, policy_number=destination.policy_number, chosen_by=actor))
            values = {**policy_values(destination), "fc_code": destination_metadata.fc_code}
            audit(session, destination.policy_number, "choose_family_head", actor,
                  {**values, "family_head_policy_number": None},
                  {**values, "family_head_policy_number": destination.policy_number})
    result = {"destination_fc_code": body.destination_fc_code, "updated": 0, "unchanged": 0, "policies": []}
    for item in body.policies:
        policy, metadata = existing[item.policy_number]
        before = {**policy_values(policy), "fc_code": metadata.fc_code}
        if metadata.fc_code != body.destination_fc_code:
            metadata.fc_code = body.destination_fc_code
            metadata.version += 1
            metadata.updated_at = now()
            audit(session, policy.policy_number, "fc_code_transfer", actor, before, {**policy_values(policy), "fc_code": metadata.fc_code})
            result["updated"] += 1
        else:
            result["unchanged"] += 1
        result["policies"].append({"policy_number": policy.policy_number,
            "from_fc_code": before["fc_code"], "to_fc_code": metadata.fc_code, "version": metadata.version})
    session.commit()
    return result
