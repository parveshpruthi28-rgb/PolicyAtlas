"""Reviewed, retry-safe advancement of paid installments in the user's register."""

from calendar import monthrange
from datetime import UTC
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import func, select

from app.commission_dates import MODE_MONTHS
from app.due_list import parse_policy_date
from app.models import Policy, PolicyChange, PolicyMetadata, now
from app.schemas import PolicyDepositRequest
from app.services import get_policy, lock_policy, policy_response, policy_values

DEPOSIT_NAMESPACE = UUID("f70c4900-8e34-4650-9dcb-564ceee81bd2")
DEPOSIT_MONTHS = MODE_MONTHS | {
    "MONTHLY": 1, "QUARTERLY": 3, "HALFYEARLY": 6,
    "YEARLY": 12, "ANNUAL": 12, "ANNUALLY": 12,
}
INTERVAL_LABELS = {1: "Monthly", 3: "Quarterly", 6: "Half-yearly", 12: "Yearly"}


def installment_preview(fup_date: str, mode: str, installments: int = 1) -> dict:
    normalized = mode.strip().upper().replace(" ", "").replace("-", "").replace("_", "")
    months = DEPOSIT_MONTHS.get(normalized)
    reason = None
    next_fup = None
    if normalized in {"S", "SP", "SINGLE", "SINGLEPREMIUM"}:
        reason = "Single-premium policies do not have recurring installments."
    elif months is None:
        reason = "Payment mode is missing or unsupported. Correct the policy's payment mode before marking it as paid."
    else:
        current = parse_policy_date(fup_date)
        if current is None:
            reason = "FUP date is blank or invalid. Correct the policy's FUP date before marking it as paid."
        else:
            # Advance one installment at a time, preserving the same month-end
            # behavior as saving each installment separately.
            for _ in range(installments):
                year, month = divmod(current.year * 12 + current.month - 1 + months, 12)
                month += 1
                if year > 9999:
                    reason = "The next FUP falls outside the supported date range."
                    break
                current = current.replace(year=year, month=month, day=min(current.day, monthrange(year, month)[1]))
            if reason is None:
                next_fup = f"{current.day:02d}/{current.month:02d}/{current.year:04d}"
    return {"current_fup_date": fup_date, "next_fup_date": next_fup, "months": months,
            "installments": installments,
            "interval_label": INTERVAL_LABELS.get(months), "can_mark_paid": reason is None, "reason": reason}


def review_id(session, policy, metadata, version=None):
    # Bind a review to both the policy incarnation and version. Recreating a
    # deleted policy number cannot revive an earlier, outstanding payment request.
    created = metadata.created_at.astimezone(UTC).isoformat()
    selected_version = metadata.version if version is None else version
    return str(uuid5(DEPOSIT_NAMESPACE, f"{session.workspace_id}/{policy.policy_number}/{created}/{selected_version}"))


def deposit_candidates(session, *, policy_number: str, limit: int):
    number = policy_number.strip()
    if not number:
        return {"total": 0, "items": []}
    query = select(Policy).join(PolicyMetadata).where(
        PolicyMetadata.deleted_at.is_(None), Policy.policy_number.icontains(number, autoescape=True),
    )
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(query.order_by((Policy.policy_number == number).desc(), Policy.policy_number).limit(limit))
    return {"total": total, "items": [{"policy_number": p.policy_number, "policy_holder": p.policy_holder} for p in rows]}


def preview_deposit(session, number, installments=1):
    policy, metadata = get_policy(session, number)
    return {"policy": policy_response(policy, metadata), "review_id": review_id(session, policy, metadata),
            **installment_preview(policy.fup_date, policy.mode, installments)}


def deposit_result(change, body):
    return {"change_id": change.id, "policy_number": change.policy_number,
            "previous_fup_date": change.before["fup_date"], "fup_date": change.after["fup_date"],
            "payment_mode": change.before["mode"], "version": body.expected_version + 1}


def mark_policy_paid(session, number: str, body: PolicyDepositRequest, actor: str):
    lock_policy(session, number)
    policy, metadata = get_policy(session, number, include_archived=True)
    change_id = str(body.review_id)
    if review_id(session, policy, metadata, body.expected_version) != change_id:
        raise HTTPException(409, "This deposit review is no longer valid. Refresh and review the policy.")
    existing = session.get(PolicyChange, change_id)
    if existing is not None:
        if (existing.action != "policy_deposit" or existing.policy_number != number
                or not existing.before or not existing.after
                or existing.before["fup_date"] != body.expected_fup_date
                or existing.before["mode"] != body.expected_mode
                or existing.after["fup_date"] != body.expected_next_fup_date
                or installment_preview(existing.before["fup_date"], existing.before["mode"], body.installments)["next_fup_date"] != existing.after["fup_date"]):
            raise HTTPException(409, "The deposit review does not match this request. Refresh and review the policy.")
        # Return the original receipt even if this policy was edited or archived
        # later. A retry never advances the date or writes another history row.
        return deposit_result(existing, body)
    if metadata.deleted_at is not None:
        raise HTTPException(409, "This policy is archived and cannot be marked as paid.")
    if (metadata.version != body.expected_version or review_id(session, policy, metadata) != change_id
            or policy.fup_date != body.expected_fup_date or policy.mode != body.expected_mode):
        raise HTTPException(409, "Policy has changed. Refresh and review the policy before marking it as paid.")
    preview = installment_preview(policy.fup_date, policy.mode, body.installments)
    if not preview["can_mark_paid"]:
        raise HTTPException(422, preview["reason"])
    if preview["next_fup_date"] != body.expected_next_fup_date:
        raise HTTPException(409, "The next FUP no longer matches the review. Refresh and review the policy.")
    before = policy_values(policy)
    policy.fup_date = preview["next_fup_date"]
    metadata.version += 1
    metadata.updated_at = now()
    change = PolicyChange(id=change_id, policy_number=number, action="policy_deposit", changed_by=actor,
                          before=before, after=policy_values(policy))
    session.add(change)
    session.commit()
    return deposit_result(change, body)
