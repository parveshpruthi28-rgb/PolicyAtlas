from app.payment_modes import canonical_mode

import hashlib
from collections import Counter
from collections.abc import Callable

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, object_session

from app.address_parser import PARSER_VERSION as ADDRESS_PARSER_VERSION
from app.address_parser import extract_addresses
from app.commission_dates import commission_candidate, commission_values
from app.commission_parser import (
    COMMISSION_FIELDS,
    extract_commission,
)
from app.commission_parser import (
    PARSER_VERSION as COMMISSION_PARSER_VERSION,
)
from app.config import Settings
from app.file_locks import lock_file_operations
from app.fpr_parser import PARSER_VERSION as FPR_PARSER_VERSION
from app.fpr_parser import extract_fpr, fpr_values
from app.import_rules import import_write_fields, nb_values
from app.models import (
    Import,
    ImportRow,
    ImportSaveJob,
    Policy,
    PolicyChange,
    PolicyMetadata,
    UploadedFile,
    Workspace,
    new_id,
    now,
)
from app.parser import PARSER_VERSION, ExtractionError, extract_nb
from app.policy_status import calculate_status
from app.schemas import POLICY_FIELDS, CommitRequest, DeleteAllPoliciesRequest, PolicyValues
from app.storage import FileStorage, StorageError
from app.xlsx_parser import MAX_POLICY_ROWS as MAX_XLSX_ROWS
from app.xlsx_parser import PARSER_VERSION as XLSX_PARSER_VERSION
from app.xlsx_parser import extract_xlsx, row_limit_message

BUSINESS_FIELDS = tuple(field for field in POLICY_FIELDS if field != "source_page")
POLICY_WRITE_LOCK = "policyatlas:policy-writes"
IMPORT_WRITE_BATCH_SIZE = 100


def policy_values(policy: Policy) -> dict:
    return {field: getattr(policy, field) for field in POLICY_FIELDS}


def prepare_fpr_create(session: Session, import_id: str, number: str) -> Import:
    lock_file_operations(session)
    draft = session.scalar(select(Import).where(Import.id == import_id).with_for_update())
    if draft is None or draft.document_type != "fpr":
        raise HTTPException(404, "FPR import not found")
    if draft.status != "preview":
        raise HTTPException(409, "FPR import is no longer ready; upload or review the receipt again")
    rows = session.scalars(select(ImportRow).where(ImportRow.import_id == draft.id)).all()
    if len(rows) != 1 or rows[0].errors or rows[0].policy_number != number:
        raise HTTPException(422, "Policy number must match the linked FPR receipt")
    return draft


def finish_fpr_create(session: Session, draft: Import, actor: str):
    draft.status = "committed"
    draft.committed_at = now()
    draft.committed_by = actor
    draft.summary = {**draft.summary, "commit_result": {"inserted": 1, "updated": 0, "unchanged": 0, "skipped": 0}}
    session.get(UploadedFile, draft.uploaded_file_id).status = "committed"


def policy_response(policy: Policy, metadata: PolicyMetadata) -> dict:
    values = policy_values(policy)
    session = object_session(policy)
    return {
        "values": values,
        "fc_code": metadata.fc_code,
        **calculate_status(values, metadata.manual_status, today=session.info.get("policy_status_date") if session else None),
        "metadata": {
            "version": metadata.version,
            "created_at": metadata.created_at,
            "updated_at": metadata.updated_at,
            "deleted_at": metadata.deleted_at,
            "manual_status": metadata.manual_status,
            "last_import_id": metadata.last_import_id,
            "created_from_commission_bill": metadata.created_from_commission_bill,
            "updated_from_commission_bill": metadata.updated_from_commission_bill,
        },
    }


def upload_response(upload: UploadedFile, import_id: str | None = None, import_status: str | None = None) -> dict:
    return {
        "id": upload.id,
        "original_filename": upload.original_filename,
        "document_type": upload.document_type,
        "uploaded_at": upload.uploaded_at,
        "uploaded_by": upload.uploaded_by,
        "byte_size": upload.byte_size,
        "file_hash": upload.file_hash,
        "status": upload.status,
        "error_message": upload.error_message,
        "duplicate_of_id": upload.duplicate_of_id,
        "import_id": import_id,
        "import_status": import_status,
        "has_original": upload.storage_path is not None,
    }


def lock_policy(session: Session, number: str):
    lock_policy_writes(session)
    # Also serializes creation when no row exists yet. Locks release with the transaction.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "policy:" + number}
    )


def lock_policies(session: Session, numbers: list[str]):
    lock_policy_writes(session)
    if numbers:
        session.execute(
            text(
                "SELECT pg_advisory_xact_lock(hashtext('policy:' || number)) "
                "FROM (SELECT unnest(CAST(:numbers AS text[])) AS number ORDER BY number) AS keys"
            ),
            {"numbers": sorted(set(numbers))},
        )


def lock_policy_writes(session: Session):
    # Shared for ordinary writes, exclusive for table-wide deletion. Acquire
    # before per-policy locks so all backend writers use the same lock order.
    session.execute(
        text("SELECT pg_advisory_xact_lock_shared(hashtext(:key))"),
        {"key": POLICY_WRITE_LOCK},
    )


def delete_all_policies(session: Session, request: DeleteAllPoliciesRequest) -> dict:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": POLICY_WRITE_LOCK},
    )
    # Block direct database writers too, while still allowing ordinary reads.
    session.execute(
        text("LOCK TABLE policies, policy_metadata, policy_changes IN SHARE ROW EXCLUSIVE MODE")
    )
    count = session.scalar(select(func.count()).select_from(Policy))
    if count != request.expected_policy_count:
        raise HTTPException(
            409,
            {
                "message": "Policy count has changed; review all policies before deleting",
                "current_policy_count": count,
            },
        )
    # Explicit deletion respects foreign keys without cascading into future
    # tables that may be linked by policy number.
    changes = session.execute(delete(PolicyChange)).rowcount
    metadata = session.execute(delete(PolicyMetadata)).rowcount
    policies = session.execute(delete(Policy)).rowcount
    # Reset only the cleared register, under the same write lock and transaction
    # as deletion. The next manual policy or committed import starts at FC00001.
    session.execute(
        update(Workspace).where(Workspace.id == session.workspace_id).values(last_fc_number=0)
    )
    session.commit()
    return {
        "deleted_policies": policies,
        "deleted_metadata": metadata,
        "deleted_changes": changes,
    }


def existing_policies(session: Session, numbers: list[str]) -> dict:
    if not numbers:
        return {}
    return {
        policy.policy_number: (policy, metadata)
        for policy, metadata in session.execute(
            select(Policy, PolicyMetadata)
            .join(PolicyMetadata)
            .where(Policy.policy_number.in_(numbers))
            .execution_options(populate_existing=True)
        )
    }


def pending_rows(session: Session, numbers: list[str], excluded_import: str) -> dict:
    result: dict[str, list[tuple[ImportRow, str]]] = {}
    if not numbers:
        return result
    for row, document_type in session.execute(
        select(ImportRow, Import.document_type)
        .join(Import, Import.id == ImportRow.import_id)
        .where(
            Import.status == "preview",
            ImportRow.policy_number.in_(numbers),
            Import.id != excluded_import,
        )
    ):
        result.setdefault(row.policy_number, []).append((row, document_type))
    return result


def receive_file(
    session: Session,
    settings: Settings,
    storage: FileStorage,
    *,
    filename: str,
    data: bytes,
    actor: str,
    rejection: str | None = None,
    actual_size: int | None = None,
    document_type: str = "nb_statement",
) -> dict:
    lock_file_operations(session)
    upload = UploadedFile(
        id=new_id(),
        original_filename=filename,
        document_type=document_type,
        file_hash=None if rejection else hashlib.sha256(data).hexdigest(),
        byte_size=actual_size if actual_size is not None else len(data),
        uploaded_by=actor,
        status="pending",
    )
    session.add(upload)
    session.commit()  # Upload history survives extraction failures.
    current_parser_version = {"commission_bill": COMMISSION_PARSER_VERSION,
                              "fpr": FPR_PARSER_VERSION, "xlsx": XLSX_PARSER_VERSION,
                              "policy_list": ADDRESS_PARSER_VERSION}.get(document_type, PARSER_VERSION)
    import_id = None
    lock_file_operations(session)
    upload = session.get(UploadedFile, upload.id, populate_existing=True)
    if upload is None:
        raise HTTPException(409, "Upload was removed during file cleanup; upload the PDF again")
    try:
        if rejection:
            raise ExtractionError(rejection)
        is_xlsx = document_type == "xlsx"
        if is_xlsx and (not filename.lower().endswith(".xlsx") or not data.startswith(b"PK\x03\x04")):
            raise ExtractionError("Only valid .xlsx Policy List workbooks are accepted")
        if not is_xlsx and (not filename.lower().endswith(".pdf") or not data.startswith(b"%PDF-")):
            raise ExtractionError("Only PDF files with a valid PDF signature are accepted")
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": "upload:" + upload.file_hash},
        )
        previous = session.execute(
            select(UploadedFile, Import)
            .join(Import, Import.uploaded_file_id == UploadedFile.id)
            .where(
                UploadedFile.file_hash == upload.file_hash,
                UploadedFile.document_type == document_type,
                UploadedFile.id != upload.id,
                Import.status.in_(["preview", "committed", "discarded"]),
            )
            # Reuse a pending review before looking at completed imports. A
            # retry must not jump back to an older, already committed receipt.
            .order_by(
                (Import.status != "discarded").desc(),
                (Import.parser_version == current_parser_version).desc(),
                (Import.status == "preview").desc(),
                UploadedFile.uploaded_at.desc(),
                UploadedFile.id,
            )
            .limit(1)
        ).first()
        if previous:
            original, original_import = previous
            upload.duplicate_of_id = original.id
            upload.storage_path = original.storage_path
            missing_policy = original_import.status == "committed" and session.scalar(
                select(ImportRow.id)
                .where(
                    ImportRow.import_id == original_import.id,
                    ImportRow.policy_number != "",
                    ~select(Policy.policy_number)
                    .where(Policy.policy_number == ImportRow.policy_number)
                    .exists(),
                )
                .limit(1)
            ) is not None
            outdated_parser = original_import.parser_version != current_parser_version
            address_recheck = document_type in {"policy_list", "fpr"} and original_import.status == "committed"
            if original_import.status != "discarded" and not missing_policy and not outdated_parser and not address_recheck:
                upload.status = "duplicate"
                import_id = original_import.id
        if import_id is None:
            # Validate Excel limits before network storage or creating import rows.
            extracted = extract_xlsx(data, max_rows=settings.max_policy_rows) if is_xlsx else None
            # Completed imports are immutable receipts. If source policies have
            # since been removed, extract a fresh preview against the current
            # register, retaining history and reusing the original PDF storage.
            if not upload.storage_path:
                key = f"{session.workspace_id}/{upload.id}/original.{'xlsx' if is_xlsx else 'pdf'}"
                storage.put(key, data)
                upload.storage_path = key
            # Persist location before parsing so a failed extraction retains its original.
            session.flush()
            parser = {"commission_bill": extract_commission,
                      "fpr": extract_fpr, "xlsx": extract_xlsx,
                      "policy_list": extract_addresses}.get(document_type, extract_nb)
            if extracted is None:
                extracted = parser(
                    data, max_pages=settings.max_pdf_pages, max_rows=settings.max_policy_rows
                )
            draft = Import(
                id=new_id(),
                uploaded_file_id=upload.id,
                parser_version=current_parser_version,
                document_type=document_type,
                status="preview",
                row_count=len(extracted.rows),
                summary={"source_totals": extracted.controls},
            )
            session.add(draft)
            session.flush()
            for index, (values, warnings) in enumerate(
                zip(extracted.rows, extracted.warnings, strict=True), 1
            ):
                errors = []
                try:
                    PolicyValues.model_validate(values)
                except ValidationError as exc:
                    errors = [
                        {"field": ".".join(map(str, error["loc"])), "message": error["msg"]}
                        for error in exc.errors(include_input=False, include_url=False)
                    ]
                session.add(
                    ImportRow(
                        import_id=draft.id,
                        row_number=index,
                        policy_number=values.get("policy_number", ""),
                        values=values,
                        warnings=warnings,
                        errors=errors,
                        source_details=extracted.details[index - 1] if extracted.details else {},
                    )
                )
            upload.status = "processed"
            import_id = draft.id
        session.commit()
    except (ExtractionError, StorageError) as exc:
        # No policies have been written; keep the history and stored original, if any.
        upload.status = "failed"
        upload.error_message = str(exc)
        session.commit()
    draft = session.get(Import, import_id) if import_id else None
    return upload_response(upload, import_id, draft.status if draft else None)


def get_policy(session: Session, number: str, *, include_archived: bool = False):
    policy = session.scalar(select(Policy).where(Policy.policy_number == number))
    metadata = session.scalar(select(PolicyMetadata).where(PolicyMetadata.policy_number == number))
    if not policy or not metadata or (metadata.deleted_at is not None and not include_archived):
        raise HTTPException(404, "Policy not found")
    return policy, metadata


def audit(
    session: Session,
    number: str,
    action: str,
    actor: str,
    before: dict | None,
    after: dict | None,
    import_id: str | None = None,
):
    session.add(
        PolicyChange(
            policy_number=number,
            action=action,
            changed_by=actor,
            before=before,
            after=after,
            import_id=import_id,
        )
    )


def ensure_mutable_fields(values: dict):
    invalid = set(values) - (set(POLICY_FIELDS) - {"policy_number"})
    if invalid:
        raise HTTPException(
            422, f"Unknown or immutable policy fields: {', '.join(sorted(invalid))}"
        )


def differences(existing: dict, incoming: dict) -> dict:
    return {
        key: {"current": existing[key], "incoming": incoming[key]}
        for key in BUSINESS_FIELDS
        if incoming[key] != "" and incoming[key] != existing[key]
    }


def other_drafts(
    row: ImportRow, pending: dict, values: dict | None = None,
    policy: Policy | None = None, metadata: PolicyMetadata | None = None,
    document_type: str = "nb_statement",
) -> list[str]:
    values = row.values if values is None else values
    others = pending.get(values["policy_number"], [])
    conflicts = set()
    writable = import_write_fields(document_type, metadata) & set(BUSINESS_FIELDS)
    for other, other_type in others:
        other_values = other.values
        if other_type == "commission_bill":
            other_values, _, _ = commission_values(other.values, other.source_details or {}, policy)
        elif other_type == "fpr":
            other_values = fpr_values(other.values, policy)
        else:
            other_values, _ = nb_values(other.values, policy, metadata)
        # Compare the effective candidates, including calculated FUP, rather
        # than comparing an advanced date against another draft's raw DueDt.
        if any(other_values.get(key, "") != values.get(key, "")
               and other_values.get(key, "") != "" and values.get(key, "") != ""
               for key in writable & import_write_fields(other_type, metadata)):
            conflicts.add(other.import_id)
    return sorted(conflicts)


def import_preview(session: Session, import_id: str, *, offset: int = 0, limit: int = 100) -> dict:
    draft = session.get(Import, import_id)
    if not draft:
        raise HTTPException(404, "Import not found")
    upload = session.get(UploadedFile, draft.uploaded_file_id)
    all_rows = session.scalars(
        select(ImportRow).where(ImportRow.import_id == draft.id).order_by(ImportRow.row_number)
    ).all()
    occurrences = Counter(row.policy_number for row in all_rows)
    numbers = list(occurrences)
    existing = existing_policies(session, numbers)
    pending = pending_rows(session, numbers, draft.id) if draft.status == "preview" else {}
    result = []
    counts = Counter()
    for row in all_rows:
        policy, metadata = existing.get(row.policy_number, (None, None))
        values = row.values
        messages = list(row.warnings)
        if values.get("mode") and not canonical_mode(values["mode"]):
            messages.append(f"Unrecognized payment mode {values['mode']!r}; left blank for review.")
        details = row.source_details or {}
        preserved = {}
        if draft.document_type == "fpr":
            values = fpr_values(values, policy)
        elif draft.document_type == "commission_bill":
            values, date_warnings, calculation = commission_values(values, details, policy)
            messages.extend(date_warnings)
            details = {**details, "fup_calculation": calculation}
        elif draft.document_type == "policy_list":
            values = {**(policy_values(policy) if policy else values), "address": row.values["address"]}
        else:
            values, preserved = nb_values(values, policy, metadata)
            if preserved:
                messages.append("Commission-sourced values are preserved. This NB statement can update only the remaining policy details; commission flags stay unchanged.")
        changes = differences(policy_values(policy), values) if policy else {}
        conflicts = other_drafts(row, pending, values, policy, metadata, draft.document_type)
        source_conflict = bool((row.source_details or {}).get("conflicting_fields"))
        action = (
            "invalid"
            if row.errors
            else "new"
            if not policy
            else "update"
            if changes
            else "unchanged"
        )
        if occurrences[row.policy_number] > 1 or conflicts or source_conflict:
            action = "conflict" if not row.errors else "invalid"
        if metadata and metadata.deleted_at and not row.errors:
            action = "archived"
        if draft.document_type == "policy_list" and (not policy or not row.values["address"].strip()):
            action = "skipped" if not row.errors else "invalid"
            messages.append("Policy number not found; no policy will be created." if not policy
                            else "Blank address; saved address will be kept.")
        if draft.document_type == "fpr" and not policy and not row.errors:
            action = "skipped"
            messages.append("Policy number not found. To create this policy, upload the FPR inside Add Policy.")
        counts[action] += 1
        result.append(
            {
                "row_id": row.id,
                "row_number": row.row_number,
                "values": values,
                "warnings": messages,
                "source_details": details,
                "preserved_commission_fields": preserved,
                "errors": row.errors,
                "proposed_action": action,
                "current_version": metadata.version if metadata else None,
                "changes": changes,
                **({"current_address": policy.address if policy else None} if draft.document_type == "policy_list" else {}),
                "conflicting_import_ids": conflicts,
                "requires_decision": action in {"update", "archived", "conflict", "invalid"},
            }
        )
    return {
        "id": draft.id,
        "status": draft.status,
        "parser_version": draft.parser_version,
        "document_type": draft.document_type,
        "uploaded_file": upload_response(upload, draft.id, draft.status),
        "total_rows": draft.row_count,
        "source_totals": draft.summary.get("source_totals"),
        "counts": dict(counts),
        "commit_result": draft.summary.get("commit_result"),
        "discard_result": draft.summary.get("discard_result"),
        "offset": offset,
        "limit": limit,
        "rows": result[offset : offset + limit],
    }


def ensure_no_active_save(session: Session, import_id: str, job_id: str | None = None):
    active = session.scalar(select(ImportSaveJob.id).where(
        ImportSaveJob.import_id == import_id, ImportSaveJob.status.in_(["queued", "running"]),
    ))
    if active and active != job_id:
        raise HTTPException(409, "This import is already saving. Check its progress; saving cannot be cancelled.")


def discard_import(session: Session, import_id: str, actor: str) -> dict:
    lock_file_operations(session)
    ensure_no_active_save(session, import_id)
    # The commit path takes the same row lock: the whole import is either
    # committed or discarded, never partially saved by racing requests.
    draft = session.scalar(select(Import).where(Import.id == import_id).with_for_update())
    if not draft:
        raise HTTPException(404, "Import not found")
    ensure_no_active_save(session, import_id)
    if draft.status == "discarded":
        return draft.summary["discard_result"]
    if draft.status != "preview":
        raise HTTPException(409, "Only a pending import can be discarded; saved policies are not affected")
    result = {"id": draft.id, "status": "discarded", "skipped": draft.row_count,
              "discarded_at": now().isoformat().replace("+00:00", "Z")}
    draft.status = "discarded"
    draft.summary = {**draft.summary, "discard_result": result, "discarded_by": actor}
    session.get(UploadedFile, draft.uploaded_file_id).status = "discarded"
    session.commit()
    return result


def commit_import(
    session: Session, import_id: str, request: CommitRequest, actor: str, *,
    job_id: str | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    on_committed: Callable[[dict], None] | None = None,
) -> dict:
    lock_file_operations(session)
    ensure_no_active_save(session, import_id, job_id)
    draft = session.scalar(select(Import).where(Import.id == import_id).with_for_update())
    if not draft:
        raise HTTPException(404, "Import not found")
    if draft.status == "committed":
        receipt = {"id": draft.id, "status": "committed", **draft.summary["commit_result"]}
        if on_committed:
            on_committed(receipt)
            session.commit()
        return receipt
    ensure_no_active_save(session, import_id, job_id)
    if draft.status != "preview":
        raise HTTPException(409, "Import is not ready to commit")
    if draft.document_type == "xlsx" and draft.row_count > MAX_XLSX_ROWS:
        raise HTTPException(422, row_limit_message(MAX_XLSX_ROWS))
    if progress:
        progress("validating", 0, draft.row_count)
    rows = session.scalars(
        select(ImportRow).where(ImportRow.import_id == draft.id).order_by(ImportRow.row_number)
    ).all()
    decisions = {decision.row_id: decision for decision in request.decisions}
    if len(decisions) != len(request.decisions):
        raise HTTPException(422, "Each row can have only one decision")
    if set(decisions) - {row.id for row in rows}:
        raise HTTPException(
            422,
            "Decision references a row outside this import. To save new policies, send "
            '{"decisions": []}. For updates, use actual row_id values from this import\'s GET preview.',
        )
    selected = [
        row for row in rows if row.id not in decisions or decisions[row.id].action != "skip"
    ]
    prepared = []
    for row in selected:
        decision = decisions.get(row.id)
        overrides = decision.overrides if decision else {}
        if draft.document_type == "fpr" and overrides:
            raise HTTPException(422, "FPR updates accept only extracted values for blank fields; overrides are not allowed")
        if draft.document_type == "policy_list":
            if overrides:
                raise HTTPException(422, "Address imports accept only addresses extracted from the Policy List PDF; overrides are not allowed")
            if row.errors or not row.values.get("address", "").strip():
                continue
        if draft.document_type == "xlsx" and set(overrides) & {"f_code", "source_page"}:
            raise HTTPException(422, "Excel imports ignore Family Code and PDF source page; FC Codes are assigned automatically")
        mutable = dict(overrides)
        if not row.policy_number:
            # A missing key can be supplied in staging; saved policy keys remain immutable.
            mutable.pop("policy_number", None)
        ensure_mutable_fields(mutable)
        if draft.document_type == "commission_bill" and set(mutable) - COMMISSION_FIELDS:
            raise HTTPException(422, "Commission bill overrides may only change mapped commission fields")
        if draft.document_type == "commission_bill" and "fup_date" in overrides:
            raise HTTPException(422, "Commission FUP uses source DueDt, Adj.Date and the saved payment mode; edit FUP separately outside this import")
        values = commission_candidate(row.values) if draft.document_type == "commission_bill" else row.values
        incoming = {**values, **overrides}
        try:
            PolicyValues.model_validate(incoming)
        except ValidationError as exc:
            raise HTTPException(
                422, {"row_id": row.id, "message": "Correct invalid fields or skip this row"}
            ) from exc
        prepared.append((row, decision, overrides, incoming))
    duplicates = [
        number
        for number, count in Counter(
            values["policy_number"] for _, _, _, values in prepared
        ).items()
        if count > 1
    ]
    if duplicates and draft.document_type != "policy_list":
        raise HTTPException(409, "Select at most one row per policy number")
    # Stable lock order prevents deadlocks between imports that touch the same policies.
    numbers = sorted({values["policy_number"] for _, _, _, values in prepared})
    if progress:
        progress("checking", 0, len(prepared))
    lock_policies(session, numbers)
    existing = existing_policies(session, numbers)
    if draft.document_type == "policy_list":
        prepared = [entry for entry in prepared if entry[3]["policy_number"] in existing
                    and not existing[entry[3]["policy_number"]][1].deleted_at]
        if len({entry[3]["policy_number"] for entry in prepared}) != len(prepared):
            raise HTTPException(409, "Conflicting addresses: apply at most one row per policy number")
    pending = pending_rows(session, numbers, draft.id)
    plans = []
    result = {"inserted": 0, "updated": 0, "unchanged": 0, "skipped": len(rows) - len(prepared)}
    for row, decision, overrides, incoming in prepared:
        policy, metadata = existing.get(incoming["policy_number"], (None, None))
        if draft.document_type == "policy_list":
            if policy is None or metadata.deleted_at:
                result["skipped"] += 1
                continue  # Address imports can never create or restore policies.
            incoming = {**policy_values(policy), "address": row.values["address"]}
        if draft.document_type == "fpr":
            if policy is None:
                result["skipped"] += 1
                continue
            incoming = fpr_values(incoming, policy)
        elif draft.document_type == "commission_bill":
            incoming, _, _ = commission_values(incoming, row.source_details or {}, policy)
        elif draft.document_type != "policy_list":
            incoming, _ = nb_values(incoming, policy, metadata)
        if (row.source_details or {}).get("conflicting_fields") and decision is None:
            raise HTTPException(
                409, {"row_id": row.id, "message": "Conflicting commission source rows require explicit apply or skip"}
            )
        if other_drafts(row, pending, incoming, policy, metadata, draft.document_type) and decision is None:
            raise HTTPException(
                409,
                {
                    "row_id": row.id,
                    "message": "Conflicting pending import requires an explicit apply or skip decision",
                },
            )
        if metadata and metadata.deleted_at:
            raise HTTPException(
                409,
                {"row_id": row.id, "message": "Policy is archived; restore it or skip this row"},
            )
        before = policy_values(policy) if policy else None
        # Commission bills can only write the explicitly mapped fields, even if
        # a future parser accidentally includes other nonempty values.
        allowed = import_write_fields(draft.document_type, metadata)
        after = (
            {
                key: incoming[key] if key in allowed and (incoming[key] != "" or key in overrides) else before[key]
                for key in POLICY_FIELDS
            }
            if before
            else {key: incoming[key] if key in allowed else "" for key in POLICY_FIELDS}
        )
        changed = before is not None and any(before[key] != after[key] for key in BUSINESS_FIELDS)
        if changed:
            if not decision or decision.expected_version != metadata.version:
                raise HTTPException(
                    409,
                    {
                        "row_id": row.id,
                        "current_version": metadata.version,
                        "message": "Update requires explicit apply and the current expected_version",
                    },
                )
        plans.append((row, policy, metadata, before, after, changed))
    # Flush bounded groups, retaining one transaction for validation, FC allocation,
    # policy values, metadata, audit history, and the final import receipt.
    if progress:
        progress("saving", 0, len(plans))
    for start in range(0, len(plans), IMPORT_WRITE_BATCH_SIZE):
        batch = plans[start:start + IMPORT_WRITE_BATCH_SIZE]
        for _row, policy, _metadata, _before, after, _changed in batch:
            if policy is None:
                session.add(Policy(**after))
        session.flush()
        for _row, policy, metadata, before, after, changed in batch:
            number = after["policy_number"]
            if policy is None:
                session.add(PolicyMetadata(
                    policy_number=number, last_import_id=draft.id,
                    created_from_commission_bill="yes" if draft.document_type == "commission_bill" else "no",
                ))
                audit(session, number, "commission_create" if draft.document_type == "commission_bill" else "import_create", actor, None, after, draft.id)
                result["inserted"] += 1
            elif changed:
                for key, value in after.items():
                    setattr(policy, key, value)
                metadata.version += 1
                metadata.updated_at = now()
                metadata.last_import_id = draft.id
                if draft.document_type == "commission_bill":
                    metadata.updated_from_commission_bill = "yes"
                action = {"commission_bill": "commission_update", "policy_list": "address_update", "fpr": "fpr_update"}.get(draft.document_type, "import_update")
                audit(session, number, action, actor, before, after, draft.id)
                result["updated"] += 1
            else:
                result["unchanged"] += 1
        session.flush()
        if progress:
            progress("saving", min(start + len(batch), len(plans)), len(plans))
    draft.status = "committed"
    draft.committed_at = now()
    draft.committed_by = actor
    draft.summary = {
        **draft.summary,
        "commit_result": result,
        "decisions": [d.model_dump() for d in request.decisions],
    }
    upload = session.get(UploadedFile, draft.uploaded_file_id)
    upload.status = "committed"
    if progress:
        progress("committing", len(plans), len(plans))
    receipt = {"id": draft.id, "status": "committed", **result}
    if on_committed:
        on_committed(receipt)
    session.commit()
    return receipt
