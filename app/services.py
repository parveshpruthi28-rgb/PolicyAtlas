import hashlib
from collections import Counter

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Import,
    ImportRow,
    Policy,
    PolicyChange,
    PolicyMetadata,
    UploadedFile,
    new_id,
    now,
)
from app.parser import PARSER_VERSION, ExtractionError, extract_nb
from app.schemas import POLICY_FIELDS, CommitRequest, PolicyValues
from app.storage import FileStorage, StorageError

BUSINESS_FIELDS = tuple(field for field in POLICY_FIELDS if field != "source_page")


def policy_values(policy: Policy) -> dict:
    return {field: getattr(policy, field) for field in POLICY_FIELDS}


def policy_response(policy: Policy, metadata: PolicyMetadata) -> dict:
    return {
        "values": policy_values(policy),
        "metadata": {
            "version": metadata.version,
            "created_at": metadata.created_at,
            "updated_at": metadata.updated_at,
            "deleted_at": metadata.deleted_at,
            "last_import_id": metadata.last_import_id,
        },
    }


def upload_response(upload: UploadedFile, import_id: str | None = None) -> dict:
    return {
        "id": upload.id,
        "original_filename": upload.original_filename,
        "uploaded_at": upload.uploaded_at,
        "uploaded_by": upload.uploaded_by,
        "byte_size": upload.byte_size,
        "file_hash": upload.file_hash,
        "status": upload.status,
        "error_message": upload.error_message,
        "duplicate_of_id": upload.duplicate_of_id,
        "import_id": import_id,
        "has_original": upload.storage_path is not None,
    }


def lock_policy(session: Session, number: str):
    # Also serializes creation when no row exists yet. Locks release with the transaction.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "policy:" + number}
    )


def lock_policies(session: Session, numbers: list[str]):
    if numbers:
        session.execute(
            text(
                "SELECT pg_advisory_xact_lock(hashtext('policy:' || number)) "
                "FROM (SELECT unnest(CAST(:numbers AS text[])) AS number ORDER BY number) AS keys"
            ),
            {"numbers": sorted(set(numbers))},
        )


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
    result: dict[str, list[ImportRow]] = {}
    if not numbers:
        return result
    for row in session.scalars(
        select(ImportRow)
        .join(Import, Import.id == ImportRow.import_id)
        .where(
            Import.status == "preview",
            ImportRow.policy_number.in_(numbers),
            Import.id != excluded_import,
        )
    ):
        result.setdefault(row.policy_number, []).append(row)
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
) -> dict:
    upload = UploadedFile(
        id=new_id(),
        original_filename=filename,
        file_hash=None if rejection else hashlib.sha256(data).hexdigest(),
        byte_size=actual_size if actual_size is not None else len(data),
        uploaded_by=actor,
        status="pending",
    )
    session.add(upload)
    session.commit()  # Upload history survives extraction failures.
    import_id = None
    try:
        if rejection:
            raise ExtractionError(rejection)
        if not filename.lower().endswith(".pdf") or not data.startswith(b"%PDF-"):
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
                UploadedFile.id != upload.id,
                Import.status.in_(["preview", "committed"]),
            )
            .order_by(UploadedFile.uploaded_at)
            .limit(1)
        ).first()
        if previous:
            original, original_import = previous
            upload.duplicate_of_id = original.id
            upload.storage_path = original.storage_path
            upload.status = "duplicate"
            import_id = original_import.id
        else:
            key = f"{upload.id}/original.pdf"
            storage.put(key, data)
            upload.storage_path = key
            # Persist location before parsing so a failed extraction retains its original.
            session.flush()
            extracted = extract_nb(
                data, max_pages=settings.max_pdf_pages, max_rows=settings.max_policy_rows
            )
            draft = Import(
                id=new_id(),
                uploaded_file_id=upload.id,
                parser_version=PARSER_VERSION,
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
    return upload_response(upload, import_id)


def get_policy(session: Session, number: str, *, include_archived: bool = False):
    policy = session.get(Policy, number)
    metadata = session.get(PolicyMetadata, number)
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


def other_drafts(row: ImportRow, pending: dict, values: dict | None = None) -> list[str]:
    values = row.values if values is None else values
    others = pending.get(values["policy_number"], [])
    return sorted(
        {
            other.import_id
            for other in others
            if any(other.values.get(key, "") != values.get(key, "") for key in BUSINESS_FIELDS)
        }
    )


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
        changes = differences(policy_values(policy), row.values) if policy else {}
        conflicts = other_drafts(row, pending)
        action = (
            "invalid"
            if row.errors
            else "new"
            if not policy
            else "update"
            if changes
            else "unchanged"
        )
        if metadata and metadata.deleted_at:
            action = "archived"
        if occurrences[row.policy_number] > 1 or conflicts:
            action = "conflict" if not row.errors else "invalid"
        counts[action] += 1
        result.append(
            {
                "row_id": row.id,
                "row_number": row.row_number,
                "values": row.values,
                "warnings": row.warnings,
                "errors": row.errors,
                "proposed_action": action,
                "current_version": metadata.version if metadata else None,
                "changes": changes,
                "conflicting_import_ids": conflicts,
                "requires_decision": action in {"update", "archived", "conflict", "invalid"},
            }
        )
    return {
        "id": draft.id,
        "status": draft.status,
        "parser_version": draft.parser_version,
        "uploaded_file": upload_response(upload, draft.id),
        "total_rows": draft.row_count,
        "source_totals": draft.summary.get("source_totals"),
        "counts": dict(counts),
        "commit_result": draft.summary.get("commit_result"),
        "offset": offset,
        "limit": limit,
        "rows": result[offset : offset + limit],
    }


def commit_import(session: Session, import_id: str, request: CommitRequest, actor: str) -> dict:
    draft = session.scalar(select(Import).where(Import.id == import_id).with_for_update())
    if not draft:
        raise HTTPException(404, "Import not found")
    if draft.status == "committed":
        return {"id": draft.id, "status": "committed", **draft.summary["commit_result"]}
    if draft.status != "preview":
        raise HTTPException(409, "Import is not ready to commit")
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
        mutable = dict(overrides)
        if not row.policy_number:
            # A missing key can be supplied in staging; saved policy keys remain immutable.
            mutable.pop("policy_number", None)
        ensure_mutable_fields(mutable)
        incoming = {**row.values, **overrides}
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
    if duplicates:
        raise HTTPException(409, "Select at most one row per policy number")
    # Stable lock order prevents deadlocks between imports that touch the same policies.
    numbers = sorted({values["policy_number"] for _, _, _, values in prepared})
    lock_policies(session, numbers)
    existing = existing_policies(session, numbers)
    pending = pending_rows(session, numbers, draft.id)
    plans = []
    result = {"inserted": 0, "updated": 0, "unchanged": 0, "skipped": len(rows) - len(selected)}
    for row, decision, overrides, incoming in prepared:
        if other_drafts(row, pending, incoming) and decision is None:
            raise HTTPException(
                409,
                {
                    "row_id": row.id,
                    "message": "Conflicting pending import requires an explicit apply or skip decision",
                },
            )
        policy, metadata = existing.get(incoming["policy_number"], (None, None))
        if metadata and metadata.deleted_at:
            raise HTTPException(
                409,
                {"row_id": row.id, "message": "Policy is archived; restore it or skip this row"},
            )
        before = policy_values(policy) if policy else None
        after = (
            {
                key: incoming[key] if incoming[key] != "" or key in overrides else before[key]
                for key in POLICY_FIELDS
            }
            if before
            else incoming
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
    for _row, policy, _metadata, _before, after, _changed in plans:
        if policy is None:
            session.add(Policy(**after))
    session.flush()
    for _row, policy, metadata, before, after, changed in plans:
        number = after["policy_number"]
        if policy is None:
            session.add(PolicyMetadata(policy_number=number, last_import_id=draft.id))
            audit(session, number, "import_create", actor, None, after, draft.id)
            result["inserted"] += 1
        elif changed:
            for key, value in after.items():
                setattr(policy, key, value)
            metadata.version += 1
            metadata.updated_at = now()
            metadata.last_import_id = draft.id
            audit(session, number, "import_update", actor, before, after, draft.id)
            result["updated"] += 1
        else:
            result["unchanged"] += 1
    session.flush()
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
    session.commit()
    return {"id": draft.id, "status": "committed", **result}
