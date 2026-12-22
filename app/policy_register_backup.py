"""Portable, text-preserving CSV register backups and owner-only reviewed restore.

Separate from encrypted disaster-recovery backups: no accounts, source files,
imports or audit history are included. ZIP paths are never extracted.
"""

import csv
import hashlib
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import File, Form, HTTPException, Request, Response, UploadFile
from sqlalchemy import DateTime, Integer, delete, func, insert, inspect, select, text, update

from app.models import (
    FamilyHead,
    Policy,
    PolicyChange,
    PolicyMetadata,
    RegisterBackupState,
    Workspace,
)
from app.register_backup import BackupError, decode_cell, encode_cell, schema_heads
from app.schemas import PolicyValues
from app.workspaces import WorkspaceDep

FORMAT = "policyatlas-policy-register-v2"
MAX_ZIP_BYTES = 16 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_ROWS = 25000
MODELS = {"policies": Policy, "policy_metadata": PolicyMetadata, "families": FamilyHead}
COLUMNS = {
    name: [c for c in model.__table__.columns if c.name not in {"workspace_id", "last_import_id"}]
    for name, model in MODELS.items()
}
EXCLUDED = ["Uploaded files", "Import history", "Change history", "Saved renewal lists",
            "User accounts and memberships"]


def aware_date(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise BackupError("Backup timestamps must include a timezone")
    return result


def valid_fc(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?i:FC)[0-9]{3,19}", value):
        raise BackupError("Invalid FC Code in backup")
    number = int(value[2:])
    if not 0 < number <= 9223372036854775807:
        raise BackupError("Invalid FC Code in backup")
    return number


def export_policy_register(engine, workspace_id):
    """Take policies, metadata, heads and FC high-water mark from one snapshot."""
    manifest = {
        "format": FORMAT,
        "created_at": datetime.now(UTC).isoformat(),
        "scope": "all_agencies_including_archived",
        "excluded": EXCLUDED,
        "tables": {},
    }
    package, expanded = io.BytesIO(), 0
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL row_security = off"))
            connection.execute(text("SET LOCAL statement_timeout = '120s'"))
            workspace = (
                connection.execute(select(Workspace.__table__).where(Workspace.id == workspace_id))
                .mappings()
                .first()
            )
            if workspace is None:
                raise BackupError("Backup workspace does not exist")
            manifest["workspace"] = {
                key: workspace[key] for key in ("id", "name", "last_fc_number")
            }
            manifest["migration_heads"] = schema_heads(connection)
            inspector = inspect(connection)
            for name, model in MODELS.items():
                if {c["name"] for c in inspector.get_columns(model.__tablename__)} != set(
                    model.__table__.columns.keys()
                ):
                    raise BackupError(
                        "Database columns differ from the exporter; update the backend first"
                    )
                buffer, count = io.StringIO(newline=""), 0
                writer = csv.writer(buffer)
                columns = COLUMNS[name]
                writer.writerow([c.name for c in columns])
                digest = hashlib.sha256()
                query = (
                    select(*columns)
                    .where(model.workspace_id == workspace_id)
                    .order_by(*model.__table__.primary_key.columns)
                )
                with archive.open(f"{name}.csv", "w") as stream:

                    def flush(buffer=buffer, digest=digest, stream=stream):
                        nonlocal expanded
                        data = buffer.getvalue().encode("utf-8")
                        expanded += len(data)
                        if expanded > MAX_EXPANDED_BYTES - 1024 * 1024:
                            raise BackupError("Register backup exceeds the 64 MiB expanded limit")
                        stream.write(data)
                        digest.update(data)
                        buffer.seek(0)
                        buffer.truncate()

                    flush()
                    with connection.execution_options(stream_results=True).execute(query) as rows:
                        for row in rows:
                            count += 1
                            if count > MAX_ROWS:
                                raise BackupError("Register backup exceeds the 25,000-policy limit")
                            writer.writerow([encode_cell(value) for value in row])
                            flush()
                manifest["tables"][name] = {
                    "columns": [c.name for c in columns],
                    "rows": count,
                    "sha256": digest.hexdigest(),
                }
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    content = package.getvalue()
    # The same validator protects both manual and scheduled exports.
    read_policy_register(content)
    return content, manifest


def read_policy_register(content):
    """Fully validate counts, values, relationships and checksums before any write."""
    if len(content) > MAX_ZIP_BYTES:
        raise BackupError("Register backup must be 16 MiB or smaller")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            expected = {"manifest.json", *(f"{name}.csv" for name in MODELS)}
            infos = archive.infolist()
            if len(infos) != len(expected) or set(archive.namelist()) != expected:
                raise BackupError(
                    "Choose a PolicyAtlas policy register ZIP; unexpected or missing files"
                )
            if any(i.flag_bits & 1 for i in infos):
                raise BackupError("Password-protected ZIP files are unsupported")
            if sum(i.file_size for i in infos) > MAX_EXPANDED_BYTES:
                raise BackupError("Register backup exceeds the 64 MiB expanded limit")
            if archive.getinfo("manifest.json").file_size > 1024 * 1024:
                raise BackupError("Invalid backup manifest size")
            manifest = json.loads(archive.read("manifest.json"))
            if manifest["format"] != FORMAT or set(manifest["tables"]) != set(MODELS):
                raise BackupError(
                    "Unsupported register backup format; use a current policy register backup"
                )
            aware_date(manifest["created_at"])
            UUID(manifest["workspace"]["id"])
            if not isinstance(manifest["workspace"]["name"], str):
                raise BackupError("Invalid backup workspace")
            counter = manifest["workspace"]["last_fc_number"]
            if type(counter) is not int or not 0 <= counter <= 9223372036854775807:
                raise BackupError("Invalid FC allocation counter")
            records = {}
            csv.field_size_limit(200_000)
            for name, columns in COLUMNS.items():
                info = manifest["tables"][name]
                headings = [c.name for c in columns]
                if info["columns"] != headings:
                    raise BackupError("Backup columns do not match this app version")
                if type(info["rows"]) is not int or not 0 <= info["rows"] <= MAX_ROWS:
                    raise BackupError("Invalid backup row count or more than 25,000 policies")
                data = archive.read(f"{name}.csv")
                if hashlib.sha256(data).hexdigest() != info["sha256"]:
                    raise BackupError("Backup checksum mismatch")
                reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
                if next(reader, None) != headings:
                    raise BackupError("Backup CSV header mismatch")
                records[name] = []
                for fields in reader:
                    if len(fields) != len(columns) or len(records[name]) >= MAX_ROWS:
                        raise BackupError("Invalid backup CSV row")
                    row = dict(zip(headings, map(decode_cell, fields), strict=True))
                    for c in columns:
                        value = row[c.name]
                        if isinstance(value, str) and "\x00" in value:
                            raise BackupError("Backup text contains an unsupported null character")
                        if value is None:
                            if not c.nullable:
                                raise BackupError("A required backup value is missing")
                        elif isinstance(c.type, DateTime):
                            row[c.name] = aware_date(value)
                        elif isinstance(c.type, Integer):
                            if (
                                not re.fullmatch(r"[1-9][0-9]{0,9}", value)
                                or int(value) > 2147483647
                            ):
                                raise BackupError("Invalid policy version")
                            row[c.name] = int(value)
                        elif len(value) > 10000:
                            raise BackupError("Backup value exceeds the supported length")
                        if (
                            value is not None
                            and getattr(c.type, "length", None)
                            and len(value) > c.type.length
                        ):
                            raise BackupError("Backup identifier exceeds the supported length")
                    PolicyValues.model_validate(
                        row if name == "policies" else {"policy_number": row["policy_number"]}
                    )
                    if name == "policy_metadata":
                        if row["manual_status"] not in {None, "surrender", "death_claim"}:
                            raise BackupError("Invalid manual policy status")
                        if any(
                            row[field] not in {"yes", "no"}
                            for field in (
                                "created_from_commission_bill",
                                "updated_from_commission_bill",
                            )
                        ):
                            raise BackupError("Invalid commission flags")
                        if valid_fc(row["fc_code"]) > counter:
                            raise BackupError("FC allocation counter is below a saved FC Code")
                    records[name].append(row)
                if len(records[name]) != info["rows"]:
                    raise BackupError("Backup row count mismatch")
            policy_numbers = [r["policy_number"] for r in records["policies"]]
            metadata = {r["policy_number"]: r for r in records["policy_metadata"]}
            if (
                len(set(policy_numbers)) != len(policy_numbers)
                or len(metadata) != len(records["policy_metadata"])
                or set(policy_numbers) != set(metadata)
            ):
                raise BackupError("Backup has duplicate policies or mismatched metadata")
            families = set()
            for head in records["families"]:
                code = head["f_code"]
                valid_fc(code)
                member = metadata.get(head["policy_number"])
                if (
                    code in families
                    or head["f_code_key"] != hashlib.sha256(code.encode()).hexdigest()
                    or member is None
                    or member["fc_code"] != code
                    or member["deleted_at"] is not None
                ):
                    raise BackupError("Invalid family head or family membership")
                UUID(head["revision"])
                families.add(code)
            # Validate the original file hashes and relationships first. Older
            # v2 archives store lowercase codes and hash their original spelling.
            for row in records["policy_metadata"]:
                row["fc_code"] = row["fc_code"].upper()
            for row in records["families"]:
                row["f_code"] = row["f_code"].upper()
                row["f_code_key"] = hashlib.sha256(row["f_code"].encode()).hexdigest()
            return manifest, records
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RuntimeError,
        NotImplementedError,
        EOFError,
        zipfile.BadZipFile,
        csv.Error,
    ) as exc:
        if isinstance(exc, BackupError):
            raise
        # Never include source cell values or parser exception strings in responses.
        raise BackupError("Invalid or damaged PolicyAtlas policy register backup") from exc


def check_schema(connection, manifest):
    current = schema_heads(connection)
    compatible = (
        len(current) == 1 and current[0] in {"0012", "0013", "0014", "0015"}
        and manifest.get("migration_heads") in [[f"{n:04d}"] for n in range(11, int(current[0]))]
    )
    if manifest.get("migration_heads") != current and not compatible:
        raise BackupError(
            "Backup schema differs from this app; restore with the matching app version"
        )


def register_counts(connection, workspace_id):
    return {
        name: connection.scalar(
            select(func.count()).select_from(model).where(model.workspace_id == workspace_id)
        )
        for name, model in MODELS.items()
    }


def register_revision(connection, workspace_id):
    """Bind replacement approval to the exact register and history reviewed."""
    digest = hashlib.sha256(workspace_id.encode())
    for model in (*MODELS.values(), PolicyChange):
        table = model.__table__
        digest.update(table.name.encode())
        rows = connection.execute(
            select(table).where(table.c.workspace_id == workspace_id)
            .order_by(*table.primary_key.columns).execution_options(stream_results=True)
        )
        for row in rows:
            digest.update(json.dumps(
                list(row), sort_keys=True, ensure_ascii=False,
                default=lambda value: value.isoformat(),
            ).encode())
            digest.update(b"\n")
    return digest.hexdigest()


def restart_family_codes(records):
    """Compact validated family assignments without changing membership or heads."""
    codes = sorted({row["fc_code"] for row in records["policy_metadata"]}, key=lambda code: (valid_fc(code), code))
    replacements = {code: f"FC{number:05d}" for number, code in enumerate(codes, 1)}
    for row in records["policy_metadata"]:
        row["fc_code"] = replacements[row["fc_code"]]
    for row in records["families"]:
        row["f_code"] = replacements[row["f_code"]]
        row["f_code_key"] = hashlib.sha256(row["f_code"].encode()).hexdigest()
    return len(codes)


def restore_policy_register(engine, workspace_id, content, *, replace_existing=False, expected_register_revision=None, restart_fc_codes=True):
    manifest, records = read_policy_register(content)
    family_count = restart_family_codes(records) if restart_fc_codes else None
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL row_security = off"))
        connection.execute(text("SET LOCAL lock_timeout = '30s'"))
        connection.execute(text("SET LOCAL statement_timeout = '120s'"))
        # Same ordering as existing register maintenance; direct SQL writers are
        # covered by table locks as well. Preview is never authority to overwrite.
        for key in ("policyatlas:file-operations", "policyatlas:policy-writes"):
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})
        connection.execute(
            text("LOCK TABLE policies, policy_metadata, family_heads, policy_changes IN SHARE ROW EXCLUSIVE MODE")
        )
        check_schema(connection, manifest)
        if replace_existing:
            if not expected_register_revision or register_revision(connection, workspace_id) != expected_register_revision:
                raise BackupError("Register changed after review; review the backup again before deleting existing data")
        elif any(register_counts(connection, workspace_id).values()):
            raise BackupError(
                "Restore requires an empty policy register; existing data was not changed"
            )
        if (
            connection.scalar(
                select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
            )
            is None
        ):
            raise BackupError("Restore workspace does not exist")
        if replace_existing:
            # Explicit workspace predicates are required: this trusted connection
            # bypasses row security. Keep deletion and insertion atomic.
            for model in (FamilyHead, PolicyChange, PolicyMetadata, Policy):
                connection.execute(delete(model).where(model.workspace_id == workspace_id))
        for name, model in MODELS.items():
            rows = records[name]
            for start in range(0, len(rows), 500):
                connection.execute(
                    insert(model),
                    [{**row, "workspace_id": workspace_id} for row in rows[start : start + 500]],
                )
        connection.execute(
            update(Workspace)
            .where(Workspace.id == workspace_id)
            .values(
                last_fc_number=family_count if restart_fc_codes else func.greatest(
                    Workspace.last_fc_number, manifest["workspace"]["last_fc_number"]
                )
            )
        )
    return manifest


def owner_only(workspace):
    if workspace.role != "owner":
        raise HTTPException(403, "Only the register owner can back up or restore policies")


def uploaded_backup(file):
    try:
        if not file.filename or not file.filename.lower().endswith(".zip"):
            raise BackupError("Choose one PolicyAtlas policy register .zip file")
        content = file.file.read(MAX_ZIP_BYTES + 1)
        if len(content) > MAX_ZIP_BYTES:
            raise HTTPException(413, "Register backup must be 16 MiB or smaller")
        return content
    finally:
        file.file.close()


def register_policy_backup_routes(application):
    @application.get("/api/v1/register-backups/download", tags=["backups"])
    def download(request: Request, workspace: WorkspaceDep):
        owner_only(workspace)
        try:
            content, _ = export_policy_register(request.app.state.engine, workspace.id)
        except BackupError as exc:
            raise HTTPException(422, str(exc)) from exc
        filename = f"PolicyAtlas-register-{workspace.id}-{datetime.now(UTC):%Y-%m-%dT%H-%M-%SZ}.zip"
        return Response(
            content,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    @application.get("/api/v1/register-backups/status", tags=["backups"])
    def status(request: Request, workspace: WorkspaceDep):
        owner_only(workspace)
        with request.app.state.session_factory() as session:
            state = session.get(RegisterBackupState, workspace.id)
            return {
                key: getattr(state, key) if state else None
                for key in ("last_attempt_at", "last_success_at", "status", "error_message")
            }

    @application.post("/api/v1/register-backups/preview", tags=["backups"])
    def preview(request: Request, workspace: WorkspaceDep, file: Annotated[UploadFile, File()]):
        owner_only(workspace)
        try:
            content = uploaded_backup(file)
            manifest, records = read_policy_register(content)
            with request.app.state.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
                connection.execute(text("SET LOCAL row_security = off"))
                check_schema(connection, manifest)
                counts = register_counts(connection, workspace.id)
                empty = not any(counts.values())
                revision = register_revision(connection, workspace.id)
                existing_archived = connection.scalar(select(func.count()).select_from(PolicyMetadata).where(
                    PolicyMetadata.workspace_id == workspace.id, PolicyMetadata.deleted_at.is_not(None),
                ))
                existing_changes = connection.scalar(select(func.count()).select_from(PolicyChange).where(
                    PolicyChange.workspace_id == workspace.id,
                ))
            archived = sum(r["deleted_at"] is not None for r in records["policy_metadata"])
            return {
                "sha256": hashlib.sha256(content).hexdigest(),
                "created_at": manifest["created_at"],
                "source_workspace": manifest["workspace"]["name"],
                "source_workspace_id": manifest["workspace"]["id"],
                "target_workspace": workspace.name,
                "policies": len(records["policies"]),
                "archived": archived,
                "family_heads": len(records["families"]),
                "fc_families": len({row["fc_code"] for row in records["policy_metadata"]}),
                "existing_policies": counts["policies"],
                "existing_archived": existing_archived,
                "existing_family_heads": counts["families"],
                "existing_changes": existing_changes,
                "register_revision": revision,
                "can_restore": empty,
                "reason": None
                if empty
                else "Choose Delete existing data before restoring to replace this register, or restore into an empty register.",
                "excluded": EXCLUDED,
            }
        except BackupError as exc:
            raise HTTPException(422, str(exc)) from exc

    @application.post("/api/v1/register-backups/restore", tags=["backups"])
    def restore(
        request: Request,
        workspace: WorkspaceDep,
        file: Annotated[UploadFile, File()],
        expected_sha256: Annotated[str, Form(pattern=r"^[0-9a-f]{64}$")],
        confirmation: Annotated[str, Form()],
        replace_existing: Annotated[bool, Form()] = False,
        # Missing boolean form fields are treated as unchecked by FastAPI.
        # String choices preserve the restart default for older upload clients.
        restart_fc_codes: Annotated[Literal["true", "false"], Form()] = "true",
        expected_register_revision: Annotated[str | None, Form(pattern=r"^[0-9a-f]{64}$")] = None,
    ):
        owner_only(workspace)
        if confirmation != ("REPLACE_EXISTING_REGISTER" if replace_existing else "RESTORE_EMPTY_REGISTER"):
            raise HTTPException(422, "Confirm restoration of the reviewed backup")
        if replace_existing and not expected_register_revision:
            raise HTTPException(422, "Review the existing register before confirming deletion")
        try:
            content = uploaded_backup(file)
            if hashlib.sha256(content).hexdigest() != expected_sha256:
                raise BackupError("Backup changed after review; upload and review it again")
            manifest = restore_policy_register(
                request.app.state.engine, workspace.id, content,
                replace_existing=replace_existing, expected_register_revision=expected_register_revision,
                restart_fc_codes=restart_fc_codes == "true",
            )
            return {
                "restored_policies": manifest["tables"]["policies"]["rows"],
                "restored_family_heads": manifest["tables"]["families"]["rows"],
            }
        except BackupError as exc:
            raise HTTPException(409, str(exc)) from exc
