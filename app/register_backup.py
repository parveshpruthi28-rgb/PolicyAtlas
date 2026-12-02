"""Legacy single-register export/restore; `run` now uses encrypted database backup."""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy import create_engine, func, insert, inspect, select, text
from sqlalchemy.engine import make_url

from app.models import (
    DEFAULT_WORKSPACE_ID,
    Import,
    ImportRow,
    Policy,
    PolicyChange,
    PolicyMetadata,
    UploadedFile,
    Workspace,
)
from app.schemas import PolicyValues

FORMAT = "policyatlas-register-v1"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
TABLES = {
    "policies": [column for column in Policy.__table__.columns if column.name != "workspace_id"],
    "policy_metadata": [
        column
        for column in PolicyMetadata.__table__.columns
        if column.name not in {"last_import_id", "workspace_id"}
    ],
}
MAX_UNCOMPRESSED = 512 * 1024 * 1024


class BackupError(ValueError):
    pass


def digest_file(path, algorithm="sha256"):
    digest = hashlib.new(algorithm)
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def encode_cell(value):
    if value is None:
        return r"\N"
    value = value.isoformat() if isinstance(value, datetime) else str(value)
    return "\\" + value if value.startswith("\\") else value


def decode_cell(value):
    if value == r"\N":
        return None
    return value[1:] if value.startswith("\\\\") else value


def schema_heads(connection):
    return sorted(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())


def export_register(engine, output: Path, *, workspace_id=DEFAULT_WORKSPACE_ID):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents accidentally replacing a previous good backup.
    with output.open("xb") as destination:
        try:
            os.chmod(output, 0o600)
            with tempfile.TemporaryDirectory(prefix="policyatlas-backup-") as directory:
                root = Path(directory)
                manifest = {
                    "format": FORMAT,
                    "created_at": datetime.now(UTC).isoformat(),
                    "scope": "all_agencies_including_archived",
                    "tables": {},
                }
                with engine.connect().execution_options(
                    isolation_level="REPEATABLE READ"
                ) as connection:
                    with connection.begin():
                        connection.execute(text("SET TRANSACTION READ ONLY"))
                        # Fail if RLS would hide rows instead of producing an incomplete backup.
                        connection.execute(text("SET LOCAL row_security = off"))
                        connection.execute(text("SET LOCAL statement_timeout = '120s'"))
                        workspace = connection.execute(
                            select(Workspace.id, Workspace.name).where(Workspace.id == workspace_id)
                        ).first()
                        if workspace is None:
                            raise BackupError("Backup workspace does not exist")
                        manifest["workspace"] = {"id": workspace.id, "name": workspace.name}
                        manifest["migration_heads"] = schema_heads(connection)
                        for name, columns in TABLES.items():
                            model = Policy if name == "policies" else PolicyMetadata
                            actual = {
                                column["name"] for column in inspect(connection).get_columns(name)
                            }
                            if actual != set(model.__table__.columns.keys()):
                                raise BackupError(
                                    "Database columns differ from this backup script; update the app checkout first"
                                )
                            path = root / f"{name}.csv"
                            count = 0
                            with path.open("w", encoding="utf-8", newline="") as stream:
                                writer = csv.writer(stream)
                                writer.writerow([column.name for column in columns])
                                query = (
                                    select(*columns)
                                    .where(model.workspace_id == workspace_id)
                                    .order_by(columns[0])
                                )
                                result = connection.execution_options(stream_results=True).execute(
                                    query
                                )
                                for row in result:
                                    writer.writerow([encode_cell(value) for value in row])
                                    count += 1
                                result.close()
                            manifest["tables"][name] = {
                                "columns": [column.name for column in columns],
                                "rows": count,
                                "sha256": digest_file(path),
                            }
                if (
                    manifest["tables"]["policies"]["rows"]
                    != manifest["tables"]["policy_metadata"]["rows"]
                ):
                    raise BackupError("Register metadata is incomplete; backup was not created")
                with zipfile.ZipFile(
                    destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
                ) as archive:
                    for name in TABLES:
                        archive.write(root / f"{name}.csv", f"{name}.csv")
                    archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            return manifest
        except BaseException:
            destination.close()
            output.unlink(missing_ok=True)
            raise


def archive_columns(name, manifest):
    columns = TABLES[name]
    if name == "policy_metadata" and manifest.get("migration_heads") in [["0003"], ["0004"], ["0005"]]:
        columns = [column for column in columns if column.name != "manual_status"]
    if name == "policy_metadata" and manifest.get("migration_heads") in [["0003"], ["0004"], ["0005"], ["0006"]]:
        columns = [column for column in columns if column.name != "fc_code"]
    return columns


def validate_archive(path):
    """Validate the whole archive before restore; never extract ZIP paths."""
    csv.field_size_limit(200_000)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != 3 or set(names) != {
            "policies.csv",
            "policy_metadata.csv",
            "manifest.json",
        }:
            raise BackupError("Unexpected files in register backup")
        if sum(item.file_size for item in archive.infolist()) > MAX_UNCOMPRESSED:
            raise BackupError("Backup is larger than the supported restore limit")
        if archive.getinfo("manifest.json").file_size > 1024 * 1024:
            raise BackupError("Invalid backup manifest size")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("format") != FORMAT or set(manifest.get("tables", {})) != set(TABLES):
            raise BackupError("Unsupported register backup format")
        for name in TABLES:
            columns = archive_columns(name, manifest)
            info = manifest["tables"][name]
            if info["columns"] != [column.name for column in columns]:
                raise BackupError("Backup columns do not match this app version")
            digest = hashlib.sha256()
            with archive.open(f"{name}.csv") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != info["sha256"]:
                raise BackupError("Backup checksum mismatch")
            count = 0
            for _ in archive_rows(archive, name):
                count += 1
            if type(info["rows"]) is not int or count != info["rows"]:
                raise BackupError("Backup row count mismatch")
        if manifest["tables"]["policies"]["rows"] != manifest["tables"]["policy_metadata"]["rows"]:
            raise BackupError("Policy and metadata counts differ")
        return manifest


def archive_rows(archive, name):
    manifest = json.loads(archive.read("manifest.json"))
    columns = archive_columns(name, manifest)
    with (
        archive.open(f"{name}.csv") as source,
        io.TextIOWrapper(source, encoding="utf-8", newline="") as stream,
    ):
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != [column.name for column in columns]:
            raise BackupError("CSV header mismatch")
        for fields in reader:
            if len(fields) != len(columns):
                raise BackupError("CSV field count mismatch")
            row = {
                column.name: decode_cell(value)
                for column, value in zip(columns, fields, strict=True)
            }
            if name == "policies":
                PolicyValues.model_validate(row)
            else:
                if "fc_code" in row and (not isinstance(row["fc_code"], str)
                        or not re.fullmatch(r"(?i:FC)[0-9]{3,19}", row["fc_code"])
                        or not 0 < int(row["fc_code"][2:]) <= 9223372036854775807):
                    raise BackupError("Invalid FC Code")
                if "fc_code" in row:
                    row["fc_code"] = row["fc_code"].upper()
                row.setdefault("manual_status", None)
                if row["manual_status"] not in {None, "surrender", "death_claim"}:
                    raise BackupError("Invalid manual policy status")
                PolicyValues.model_validate({"policy_number": row["policy_number"]})
                if row["created_from_commission_bill"] not in {"yes", "no"} or row[
                    "updated_from_commission_bill"
                ] not in {"yes", "no"}:
                    raise BackupError("Invalid commission metadata")
                if not row["version"] or not re.fullmatch(r"[1-9][0-9]*", row["version"]):
                    raise BackupError("Invalid policy version")
                row["version"] = int(row["version"])
                for field in ("created_at", "updated_at", "deleted_at"):
                    if row[field] is None and field == "deleted_at":
                        continue
                    row[field] = datetime.fromisoformat(row[field])
                    if row[field].tzinfo is None:
                        raise BackupError("Backup timestamps must include a timezone")
            yield row


def restore_register(engine, path, confirmation, *, workspace_id=None):
    if confirmation != "RESTORE_EMPTY_REGISTER":
        raise BackupError("Restore requires --confirm RESTORE_EMPTY_REGISTER")
    manifest = validate_archive(path)
    workspace_id = workspace_id or manifest.get("workspace", {}).get("id", DEFAULT_WORKSPACE_ID)
    with zipfile.ZipFile(path) as archive, engine.begin() as connection:
        # RLS must never hide existing data from the empty-database check.
        connection.execute(text("SET LOCAL row_security = off"))
        connection.execute(text("SET LOCAL lock_timeout = '30s'"))
        # Same lock order as file maintenance: uploads first, policy writes second.
        for key in ("policyatlas:file-operations", "policyatlas:policy-writes"):
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})
        connection.execute(
            text(
                "LOCK TABLE policies, policy_metadata, policy_changes, uploaded_files, imports, import_rows IN SHARE ROW EXCLUSIVE MODE"
            )
        )
        current_heads = schema_heads(connection)
        # Earlier archives are validated against their original column layout;
        # the new nullable status override defaults to Automatic on restore.
        compatible_older_heads = {"0004": [["0003"]], "0005": [["0003"], ["0004"]],
                                  "0006": [["0003"], ["0004"], ["0005"]],
                                  "0007": [["0003"], ["0004"], ["0005"], ["0006"]],
                                  "0008": [["0003"], ["0004"], ["0005"], ["0006"], ["0007"]],
                                  "0009": [["0003"], ["0004"], ["0005"], ["0006"], ["0007"], ["0008"]],
                                  "0010": [["0003"], ["0004"], ["0005"], ["0006"], ["0007"], ["0008"], ["0009"]],
                                  "0011": [[f"{n:04d}"] for n in range(3, 11)],
                                  "0012": [[f"{n:04d}"] for n in range(3, 12)],
                                  "0013": [[f"{n:04d}"] for n in range(3, 13)],
                                  "0014": [[f"{n:04d}"] for n in range(3, 14)],
                                  "0015": [[f"{n:04d}"] for n in range(3, 15)]}
        if current_heads != manifest["migration_heads"] and manifest["migration_heads"] not in (
            compatible_older_heads.get(current_heads[0], []) if len(current_heads) == 1 else []
        ):
            raise BackupError(
                "Schema versions differ; use the matching app migrations before restoring"
            )
        if not connection.scalar(select(Workspace.id).where(Workspace.id == workspace_id)):
            raise BackupError("Restore workspace does not exist; create it first")
        for model in (Policy, PolicyMetadata, PolicyChange, UploadedFile, Import, ImportRow):
            if connection.scalar(
                select(func.count()).select_from(model).where(model.workspace_id == workspace_id)
            ):
                raise BackupError(
                    "Restore requires an empty application database within the target workspace; existing data was not changed"
                )
        for name, model in [("policies", Policy), ("policy_metadata", PolicyMetadata)]:
            batch = []
            for row in archive_rows(archive, name):
                row["workspace_id"] = workspace_id
                batch.append(row)
                if len(batch) == 500:
                    connection.execute(insert(model), batch)
                    batch.clear()
            if batch:
                connection.execute(insert(model), batch)
        if current_heads in [[f"{n:04d}"] for n in range(9, 16)] and manifest["migration_heads"] not in [[f"{n:04d}"] for n in range(9, 16)]:
            connection.execute(text("""
                WITH families AS (
                    SELECT p.f_code,
                           (array_agg(m.fc_code ORDER BY substring(m.fc_code FROM 3)::numeric, m.fc_code))[1] AS code
                    FROM policies p JOIN policy_metadata m USING (workspace_id, policy_number)
                    WHERE p.workspace_id = :workspace AND btrim(p.f_code, E' \t\r\n') <> ''
                    GROUP BY p.f_code
                )
                UPDATE policy_metadata m SET fc_code = f.code
                FROM policies p JOIN families f USING (f_code)
                WHERE p.workspace_id = :workspace AND m.workspace_id = p.workspace_id
                      AND m.policy_number = p.policy_number
            """), {"workspace": workspace_id})
    return manifest


def google_access_token(token):
    required = ("client_id", "client_secret", "refresh_token")
    if not isinstance(token, dict) or not all(
        isinstance(token.get(key), str) and token[key] for key in required
    ):
        raise BackupError("Google authorization is incomplete; run the Drive setup helper")
    response = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            **{key: token[key] for key in required},
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["access_token"]


def upload_to_drive(path, token, folder_id):
    manifest = validate_archive(path)
    name = "PolicyAtlas-register-" + datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ") + ".zip"
    return upload_backup_file(path, token, folder_id, name=name, properties={
        "policyatlas_backup": FORMAT,
        "workspace_id": manifest.get("workspace", {}).get("id", DEFAULT_WORKSPACE_ID),
    })


def upload_backup_file(path, token, folder_id, *, name, properties):
    """Upload an already validated backup; verify the remote size and content hash."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
        raise BackupError("Invalid Drive folder ID")
    headers = {"Authorization": f"Bearer {google_access_token(token)}"}
    # Check the destination really is a folder visible to this OAuth client.
    folder = httpx.get(
        f"https://www.googleapis.com/drive/v3/files/{folder_id}",
        headers=headers,
        params={"fields": "id,mimeType,trashed"},
        timeout=30,
    )
    folder.raise_for_status()
    if folder.json().get("mimeType") != "application/vnd.google-apps.folder" or folder.json().get(
        "trashed"
    ):
        raise BackupError("Drive destination is not an available folder")
    size = Path(path).stat().st_size
    response = httpx.post(
        "https://www.googleapis.com/upload/drive/v3/files",
        params={"uploadType": "resumable", "fields": "id,name,size,md5Checksum"},
        headers={
            **headers,
            "X-Upload-Content-Type": "application/zip",
            "X-Upload-Content-Length": str(size),
        },
        json={
            "name": name,
            "parents": [folder_id],
            "appProperties": properties,
        },
        timeout=30,
    )
    response.raise_for_status()
    location = response.headers.get("Location", "")
    parsed = urlparse(location)
    if (
        parsed.scheme != "https"
        or parsed.hostname
        not in {"www.googleapis.com", "drive.googleapis.com", "content.googleapis.com"}
        or parsed.username
    ):
        raise BackupError("Unexpected Drive upload destination")
    with Path(path).open("rb") as stream:
        uploaded = httpx.put(
            location,
            headers={**headers, "Content-Length": str(size), "Content-Type": "application/zip"},
            content=stream,
            timeout=300,
        )
    uploaded.raise_for_status()
    result = uploaded.json()
    if (
        int(result.get("size", -1)) != size
        or result.get("md5Checksum") != digest_file(path, "md5")
        or not result.get("id")
    ):
        raise BackupError("Drive upload could not be verified; check the folder before retrying")
    return result


def environment_engine(key, *, pool_size=1):
    value = os.environ.get(key, "")
    if not value:
        raise BackupError(
            f"Set {key} in the environment; credentials are never read from app .env files"
        )
    url = make_url(value)
    if url.get_backend_name() not in {"postgres", "postgresql"}:
        raise BackupError("A PostgreSQL database URL is required")
    url = url.set(drivername="postgresql+psycopg")
    return create_engine(
        url, hide_parameters=True, pool_size=pool_size, max_overflow=0, connect_args={"connect_timeout": 15}
    )


def retention_candidates(
    files,
    *,
    now=None,
    keep_weekly=4,
    keep_monthly=3,
    protected_id=None,
    workspace_id=DEFAULT_WORKSPACE_ID,
    backup_format=FORMAT,
    filename_pattern=r"PolicyAtlas-register-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z\.zip",
):
    now = now or datetime.now(UTC)
    managed = []
    for item in files:
        if item.get("appProperties", {}).get("workspace_id", DEFAULT_WORKSPACE_ID) != workspace_id:
            continue
        if item.get("appProperties", {}).get("policyatlas_backup") != backup_format:
            continue
        if not re.fullmatch(filename_pattern, item.get("name", "")):
            continue
        timestamp = datetime.fromisoformat(item["createdTime"].replace("Z", "+00:00"))
        managed.append((timestamp, item["id"]))
    managed.sort(reverse=True)
    keep = {identity for _, identity in managed[:keep_weekly]}
    months = set()
    for timestamp, identity in managed:
        month = timestamp.strftime("%Y-%m")
        if month < now.strftime("%Y-%m") and month not in months and len(months) < keep_monthly:
            months.add(month)
            keep.add(identity)
    keep.add(protected_id)
    return [identity for _, identity in managed if identity not in keep]


def prune_drive_backups(token, folder_id, protected_id, *, workspace_id=DEFAULT_WORKSPACE_ID,
                        backup_format=FORMAT,
                        filename_pattern=r"PolicyAtlas-register-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z\.zip"):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", folder_id):
        raise BackupError("Invalid Drive folder ID")
    headers = {"Authorization": f"Bearer {google_access_token(token)}"}
    files, page_token = [], None
    while True:
        response = httpx.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=headers,
            params={
                "q": f"'{folder_id}' in parents and trashed = false and appProperties has {{ key='policyatlas_backup' and value='{backup_format}' }}",
                "fields": "nextPageToken,files(id,name,createdTime,appProperties)",
                "pageSize": 1000,
                **({"pageToken": page_token} if page_token else {}),
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        files.extend(payload.get("files", []))
        page_token = payload.get("nextPageToken")
        if not page_token:
            break
    candidates = retention_candidates(files, protected_id=protected_id, workspace_id=workspace_id,
                                      backup_format=backup_format, filename_pattern=filename_pattern)
    for identity in candidates:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", identity):
            raise BackupError("Unexpected Drive file ID during retention")
        response = httpx.patch(
            f"https://www.googleapis.com/drive/v3/files/{identity}",
            headers=headers,
            json={"trashed": True},
            timeout=30,
        )
        response.raise_for_status()
    return len(candidates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export")
    export.add_argument("--output", type=Path, required=True)
    export.add_argument(
        "--workspace-id", default=(os.environ.get("BACKUP_WORKSPACE_ID") or DEFAULT_WORKSPACE_ID)
    )
    check = sub.add_parser("check")
    check.add_argument("--archive", type=Path, required=True)
    restore = sub.add_parser("restore")
    restore.add_argument("--archive", type=Path, required=True)
    restore.add_argument("--confirm", required=True)
    restore.add_argument(
        "--workspace-id",
        help="Explicit target workspace; defaults to the workspace recorded in the archive",
    )
    sub.add_parser("run", help="Run the encrypted whole-database backup, including Auth and all workspaces")
    args = parser.parse_args()
    engine = None
    try:
        if args.command == "check":
            manifest = validate_archive(args.archive)
        elif args.command == "restore":
            engine = environment_engine("RESTORE_DATABASE_URL")
            manifest = restore_register(
                engine, args.archive, args.confirm, workspace_id=args.workspace_id
            )
        elif args.command == "export":
            engine = environment_engine("BACKUP_DATABASE_URL")
            manifest = export_register(engine, args.output, workspace_id=args.workspace_id)
        else:
            from app.database_backup import main as database_main

            return database_main()
        print("Register records:", manifest["tables"]["policies"]["rows"])
        return 0
    except BackupError as exc:
        print(f"Backup error: {exc}", file=sys.stderr)
        return 1
    except Exception:
        # DB URLs, CSV values, OAuth tokens and HTTP bodies must never reach CI logs.
        print(
            "Backup operation failed. Check database access, archive validity, or Google authorization. No credentials or policy values were logged.",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
