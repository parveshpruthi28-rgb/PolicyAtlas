"""Admin-only, encrypted application-record exports scoped by workspace or owner.

This format is separate from whole-database dumps and legacy register CSVs.
It contains JSONL records, never Supabase Auth credentials or PDF contents.
"""

import argparse
import hashlib
import io
import json
import os
import sys
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import inspect, select, text

from app.auth import current_user
from app.database_backup import cipher, private_write
from app.models import Base, Membership, UserProfile, Workspace
from app.register_backup import BackupError

FORMAT = "policyatlas-workspace-v1"
MAX_BYTES = 64 * 1024 * 1024
MAX_ENCRYPTED = MAX_BYTES * 4 // 3 + 4096
TABLES = {table.name: table for table in Base.metadata.sorted_tables}


class ScopedBackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: UUID | None = Field(default=None, description="Select exactly one workspace_id or user_id")
    user_id: str | None = Field(default=None, min_length=1, max_length=200,
                                description="Export all workspaces owned by this application user")
    encryption_key: SecretStr = Field(description="Fernet key generated and retained by the administrator")


def backup_admin(request: Request, actor: Annotated[str, Depends(current_user)]):
    if actor not in request.app.state.settings.backup_admin_user_ids:
        raise HTTPException(403, "Backup administrator access required")
    return actor


def json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError("Unsupported backup value")


def export_workspace_backup(engine, *, key, workspace_id=None, user_id=None):
    if (workspace_id is None) == (user_id is None):
        raise HTTPException(422, "Provide exactly one of workspace_id or user_id")
    try:
        encryption = cipher(key)
    except BackupError as exc:
        raise HTTPException(422, "Provide a valid Fernet encryption_key; retain it for recovery") from exc
    manifest = {
        "format": FORMAT,
        "created_at": datetime.now(UTC).isoformat(),
        "scope": "workspace" if workspace_id is not None else "user_owned_workspaces",
        "selection": {"workspace_id": workspace_id} if workspace_id is not None else {"user_id": user_id},
        "tables": {},
        "excluded": ["Supabase Auth login records and password hashes", "PDF/Storage file contents",
                     "Database schema/roles and external project configuration"],
    }
    package = io.BytesIO()
    total = 0
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            # Fail closed if database RLS would silently omit selected records.
            connection.execute(text("SET LOCAL row_security = off"))
            connection.execute(text("SET LOCAL statement_timeout = '120s'"))
            if workspace_id is not None:
                if connection.scalar(select(Workspace.id).where(Workspace.id == workspace_id)) is None:
                    raise HTTPException(404, "Backup workspace not found")
                selected = [workspace_id]
            else:
                if connection.scalar(select(UserProfile.id).where(UserProfile.id == user_id)) is None:
                    raise HTTPException(404, "Backup user profile not found")
                selected = list(connection.scalars(select(Membership.workspace_id).where(
                    Membership.user_id == user_id, Membership.role == "owner",
                ).order_by(Membership.workspace_id)))
            manifest["workspace_ids"] = selected
            manifest["migration_heads"] = sorted(connection.scalars(text("SELECT version_num FROM alembic_version")))
            profile_ids = select(Membership.user_id).where(Membership.workspace_id.in_(selected))
            inspector = inspect(connection)
            with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, table in TABLES.items():
                    if {column["name"] for column in inspector.get_columns(name)} != set(table.c.keys()):
                        raise HTTPException(409, "Database columns differ from the backup exporter; update the backend first")
                    if name == "workspaces":
                        predicate = table.c.id.in_(selected)
                    elif name == "user_profiles":
                        predicate = table.c.id.in_(profile_ids)
                        if user_id is not None:
                            predicate = predicate | (table.c.id == user_id)
                    elif "workspace_id" in table.c:
                        predicate = table.c.workspace_id.in_(selected)
                    else:
                        raise HTTPException(409, "Application table has no defined backup scope; update the exporter")
                    query = select(table).where(predicate).order_by(*table.primary_key.columns)
                    path = f"data/{name}.jsonl"
                    count, size = 0, 0
                    digest = hashlib.sha256()
                    with archive.open(path, "w") as stream:
                        with connection.execution_options(stream_results=True).execute(query) as result:
                            for row in result.mappings():
                                data = (json.dumps(dict(row), default=json_value, ensure_ascii=False,
                                                   separators=(",", ":")) + "\n").encode()
                                total += len(data)
                                if total > MAX_BYTES:
                                    raise HTTPException(413, "Scoped backup exceeds the 64 MiB limit; export individual workspaces")
                                stream.write(data)
                                digest.update(data)
                                size += len(data)
                                count += 1
                    manifest["tables"][name] = {"path": path, "columns": list(table.c.keys()),
                                                "rows": count, "bytes": size, "sha256": digest.hexdigest()}
                metadata = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
                if total + len(metadata) > MAX_BYTES:
                    raise HTTPException(413, "Scoped backup exceeds the 64 MiB limit; export individual workspaces")
                archive.writestr("manifest.json", metadata)
    if package.tell() > MAX_BYTES:
        raise HTTPException(413, "Scoped backup exceeds the 64 MiB limit; export individual workspaces")
    return encryption.encrypt(package.getvalue()), manifest


def register_backup_routes(application):
    @application.post(
        "/api/v1/backups/export", tags=["backups"], response_class=Response,
        summary="Download an encrypted backup by workspace or owner (administrator only)",
        description="Requires BACKUP_ADMIN_USER_IDS. Provide exactly one workspace_id or user_id and a private Fernet encryption_key. Includes all application tables in the selected scope, including archived policies, imports and audit history. Excludes PDFs and Supabase Auth login records. User selection includes owned workspaces only.",
        responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def export(body: ScopedBackupRequest, request: Request, actor: Annotated[str, Depends(backup_admin)]):
        content, manifest = export_workspace_backup(
            request.app.state.engine, key=body.encryption_key.get_secret_value(),
            workspace_id=str(body.workspace_id) if body.workspace_id is not None else None,
            user_id=body.user_id,
        )
        scope = "workspace" if body.workspace_id is not None else "user"
        stamp = datetime.fromisoformat(manifest["created_at"]).strftime("%Y-%m-%dT%H-%M-%SZ")
        return Response(content, media_type="application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="PolicyAtlas-{scope}-{stamp}.zip.fernet"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })


def read_workspace_backup(path, key):
    """Authenticate and validate the package before exposing any recovery files."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_ENCRYPTED:
            raise BackupError("Scoped backup exceeds the supported size limit")
        content = cipher(key).decrypt(path.read_bytes())
    except FileNotFoundError as exc:
        raise BackupError("Backup archive not found; check --archive") from exc
    except InvalidToken as exc:
        raise BackupError("Wrong encryption key or damaged scoped backup") from exc
    if len(content) > MAX_BYTES:
        raise BackupError("Scoped backup exceeds the supported size limit")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_BYTES:
                raise BackupError("Uncompressed scoped backup exceeds the supported size limit")
            manifest = json.loads(archive.read("manifest.json"))
            names = set(TABLES)
            if not any(
                str(version).isdecimal() and int(version) >= 17
                for version in manifest.get("migration_heads", [])
            ):
                names.discard("renewal_lists")
            if not any(
                str(version).isdecimal() and int(version) >= 18
                for version in manifest.get("migration_heads", [])
            ):
                names.discard("renewal_list_entries")
            if manifest.get("migration_heads") in [[f"{n:04d}"] for n in range(4, 14)]:
                names.discard("import_save_jobs")
            if manifest.get("migration_heads") in [[f"{n:04d}"] for n in range(4, 11)]:
                names.discard("register_backup_states")
            # Archives made before family-head selection have no such table.
            # Verify their original files without inventing missing records.
            if manifest.get("migration_heads") == ["0004"]:
                names.discard("family_heads")
            expected = {"manifest.json"} | {f"data/{name}.jsonl" for name in names}
            if len(archive.namelist()) != len(expected) or set(archive.namelist()) != expected:
                raise BackupError("Unexpected files in scoped backup")
            if manifest["format"] != FORMAT or set(manifest["tables"]) != names:
                raise BackupError("Unsupported scoped backup format")
            files = {}
            for name, table in TABLES.items():
                if name not in names:
                    continue
                info = manifest["tables"][name]
                columns = list(table.c.keys())
                if name == "user_profiles" and manifest.get("migration_heads") in [[f"{n:04d}"] for n in range(4, 15)]:
                    columns = ["id", "created_at"]
                if name == "policy_metadata" and manifest.get("migration_heads") in [["0004"], ["0005"]]:
                    columns.remove("manual_status")
                if manifest.get("migration_heads") in [["0004"], ["0005"], ["0006"]]:
                    if name == "policy_metadata":
                        columns.remove("fc_code")
                    elif name == "workspaces":
                        columns.remove("last_fc_number")
                if info["path"] != f"data/{name}.jsonl" or info["columns"] != columns:
                    raise BackupError("Scoped backup columns do not match this app version")
                data = archive.read(info["path"])
                if len(data) != info["bytes"] or hashlib.sha256(data).hexdigest() != info["sha256"]:
                    raise BackupError("Scoped backup checksum or size mismatch")
                count = 0
                for line in data.splitlines():
                    record = json.loads(line)
                    if not isinstance(record, dict) or set(record) != set(columns):
                        raise BackupError("Scoped backup record columns do not match")
                    count += 1
                if count != info["rows"]:
                    raise BackupError("Scoped backup row count mismatch")
                files[info["path"]] = data
            files["manifest.json"] = archive.read("manifest.json")
            return manifest, files
    except (zipfile.BadZipFile, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("Invalid scoped backup package") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "unpack"])
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.command == "unpack" and args.output_dir is None:
        parser.error("unpack requires --output-dir")
    try:
        manifest, files = read_workspace_backup(args.archive, os.environ.get("BACKUP_ENCRYPTION_KEY", "").strip())
        if args.command == "unpack":
            try:
                args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            except FileExistsError as exc:
                raise BackupError("Recovery output directory already exists; choose a new --output-dir") from exc
            try:
                (args.output_dir / "data").mkdir(mode=0o700)
                for name, data in files.items():
                    private_write(args.output_dir / name, data)
            except BaseException:
                for name in files:
                    (args.output_dir / name).unlink(missing_ok=True)
                (args.output_dir / "data").rmdir()
                args.output_dir.rmdir()
                raise
        print("Scoped backup verified. Workspaces:", len(manifest["workspace_ids"]),
              "Policies:", manifest["tables"]["policies"]["rows"])
        return 0
    except BackupError as exc:
        print(f"Scoped backup error: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("Scoped backup failed; check the archive, key and local file permissions. Raw errors suppressed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
