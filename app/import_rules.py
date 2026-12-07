"""Field precedence for reviewed policy imports."""

from app.commission_parser import COMMISSION_FIELDS
from app.fpr_parser import FPR_FIELDS
from app.payment_modes import canonical_mode
from app.models import Policy, PolicyMetadata
from app.schemas import POLICY_FIELDS

COMMISSION_PROTECTED_FIELDS = frozenset({
    "policy_holder", "plan", "ppt", "fup_date", "commencement_date",
    "base_premium", "total_premium",
})


def has_commission_source(metadata: PolicyMetadata | None) -> bool:
    return metadata is not None and (
        metadata.created_from_commission_bill == "yes"
        or metadata.updated_from_commission_bill == "yes"
    )


def nb_values(values: dict, policy: Policy | None, metadata: PolicyMetadata | None) -> tuple[dict, dict]:
    incoming = dict(values)
    incoming["mode"] = canonical_mode(incoming["mode"])
    preserved = {}
    if policy is not None and has_commission_source(metadata):
        for field in POLICY_FIELDS:
            if field in COMMISSION_PROTECTED_FIELDS:
                current = getattr(policy, field)
                preserved[field] = {"current": current, "incoming": values[field]}
                # Preserve even empty values; NB must never fill these fields.
                incoming[field] = current
    return incoming, preserved


def import_write_fields(document_type: str, metadata: PolicyMetadata | None) -> set[str]:
    if document_type == "fpr":
        return set(FPR_FIELDS)
    if document_type == "policy_list":
        return {"policy_number", "address"}
    if document_type == "commission_bill":
        return set(COMMISSION_FIELDS)
    fields = set(POLICY_FIELDS) - ({"f_code", "source_page"} if document_type == "xlsx" else set())
    if has_commission_source(metadata):
        return fields - COMMISSION_PROTECTED_FIELDS
    return fields
