"""Encrypted whole-database backups, including Supabase Auth and every workspace.

This module never restores a database. `unpack` only creates private local files
for a separately reviewed restore into a new, disposable database/project.
"""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text

from app.models import Base
from app.register_backup import (
    BackupError,
    digest_file,
    environment_engine,
    prune_drive_backups,
    upload_backup_file,
)

FORMAT = "policyatlas-database-v1"
FILENAME_PATTERN = r"PolicyAtlas-database-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z\.zip\.fernet"
# Fernet authenticates the entire payload before releasing plaintext. Bound
# memory use on CI; a larger database should move to a streaming backup format.
MAX_PLAINTEXT = 256 * 1024 * 1024
MAX_ENCRYPTED = (MAX_PLAINTEXT * 4 // 3) + 4096
MEMBERS = {"database.dump", "roles.sql", "recovery.json", "manifest.json"}
REQUIRED_TABLES = {f"public.{table}" for table in Base.metadata.tables} | {
    "public.alembic_version", "auth.users", "auth.identities",
}
RECOVERY_KEYS = {"ALLOWED_USER_IDS", "ACCOUNT_ADMIN_USER_IDS", "LEGACY_REGISTER_OWNER_ID", "SUPABASE_URL",
                 "SUPABASE_STORAGE_BUCKET", "AUTH_MODE"}


def cipher(key):
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError) as exc:
        raise BackupError("Set a valid BACKUP_ENCRYPTION_KEY; use the keygen command first") from exc


@contextmanager
def private_directory(prefix):
    # PostgreSQL tools create plaintext files here. These are private even when
    # the caller's umask would otherwise allow other local users to read them.
    with tempfile.TemporaryDirectory(prefix=prefix) as directory:
        os.chmod(directory, 0o700)
        yield Path(directory)


def private_write(path, content):
    with Path(path).open("xb") as stream:
        os.chmod(path, 0o600)
        stream.write(content)


def postgres_environment(engine):
    """Pass credentials via the child environment, never command-line arguments."""
    url = engine.url
    if url.port == 6543:
        raise BackupError("Use the PostgreSQL direct connection or session pooler, not transaction pooling")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env.update({"PGHOST": url.host or "", "PGPORT": str(url.port or 5432),
                "PGDATABASE": url.database or "postgres", "PGUSER": url.username or "postgres",
                "PGPASSWORD": url.password or "", "PGCONNECT_TIMEOUT": "15",
                "PGAPPNAME": "PolicyAtlas database backup",
                "PGOPTIONS": "-c default_transaction_read_only=on -c statement_timeout=600000"})
    for key in ("host", "port", "sslmode", "sslrootcert", "sslcert", "sslkey", "sslpassword"):
        if key in url.query:
            env["PG" + key.upper()] = url.query[key]
    return env


def pg_tool(tool, *arguments, engine=None):
    """Discard raw errors, which can contain connection strings or row values."""
    try:
        result = subprocess.run(
            [tool, *map(str, arguments)], check=False, capture_output=True, timeout=900,
            env=postgres_environment(engine) if engine is not None else None,
        )
    except FileNotFoundError as exc:
        raise BackupError(f"Install PostgreSQL client tools: {tool} is unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupError(f"{tool} exceeded the backup time limit") from exc
    if result.returncode:
        reason = "check database access and PostgreSQL client/server compatibility"
        error = result.stderr.lower()
        if b"permission denied" in error:
            reason = "the backup role lacks permission to read the complete database"
        elif b"version mismatch" in error:
            reason = "install a PostgreSQL client version at least as new as the server"
        raise BackupError(f"{tool} failed: {reason}; raw output suppressed")
    return result.stdout


def recovery_config(value=None):
    try:
        config = json.loads(value or "{}")
    except (ValueError, TypeError) as exc:
        raise BackupError("BACKUP_APP_CONFIG_JSON must be a JSON object") from exc
    if not isinstance(config, dict) or set(config) - RECOVERY_KEYS:
        raise BackupError("Recovery configuration contains unsupported settings; credentials must stay separate")
    return config


def inventory(connection):
    names = connection.execute(text("""
        SELECT n.nspname, c.relname, c.relkind FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p') AND n.nspname NOT LIKE 'pg\\_%' ESCAPE '\\'
          AND n.nspname <> 'information_schema'
        ORDER BY n.nspname, c.relname
    """)).all()
    tables = {}
    quote = connection.dialect.identifier_preparer.quote_identifier
    for schema, table, kind in names:
        qualified = f"{quote(schema)}.{quote(table)}"
        tables[f"{schema}.{table}"] = {"rows": connection.scalar(text(f"SELECT count(*) FROM {qualified}")), "kind": kind}
    missing = REQUIRED_TABLES - tables.keys()
    if missing:
        raise BackupError("Required application/Auth tables are missing; refusing an incomplete database backup")
    return tables


def validate_dump(path, tables=None):
    with Path(path).open("rb") as stream:
        if stream.read(5) != b"PGDMP":
            raise BackupError("Invalid PostgreSQL custom-format dump")
    listing = pg_tool("pg_restore", "--list", path).decode()
    # Read/decompress the complete dump without connecting to or modifying a DB.
    pg_tool("pg_restore", "--file", os.devnull, path)
    expected = REQUIRED_TABLES if tables is None else {name for name, info in tables.items() if info.get("kind") != "p"}
    for table in expected:
        schema, name = table.split(".", 1)
        if f" TABLE DATA {schema} {name} " not in listing:
            # Early v1 manifests did not record relkind. Confirm the table is
            # partitioned from its own schema definition rather than assuming
            # that any empty table can safely lack a TABLE DATA entry.
            if tables is not None and "kind" not in tables[table]:
                definition = pg_tool("pg_restore", "--schema-only", "--schema", schema,
                                     "--table", name, "--no-owner", "--no-privileges",
                                     "--file=-", path).decode()
                if re.search(r"\n\)\nPARTITION BY (?:RANGE|LIST|HASH) \(", definition):
                    continue
            raise BackupError("The dump is missing inventoried table data; refusing an incomplete backup")


def export_database(engine, output, key, *, app_config=None):
    encryption = cipher(key)
    config = recovery_config(json.dumps(app_config or {}))
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the destination first and never replace a previous good backup.
    with output.open("xb") as destination:
        os.chmod(output, 0o600)
        try:
            with private_directory("policyatlas-database-") as root:
                dump, roles = root / "database.dump", root / "roles.sql"
                with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
                    with connection.begin():
                        connection.execute(text("SET TRANSACTION READ ONLY"))
                        connection.execute(text("SET LOCAL row_security = off"))
                        connection.execute(text("SET LOCAL statement_timeout = '120s'"))
                        snapshot = connection.scalar(text("SELECT pg_export_snapshot()"))
                        manifest = {
                            "format": FORMAT, "created_at": datetime.now(UTC).isoformat(),
                            "scope": "whole_database_all_workspaces_including_auth",
                            "server_version": connection.scalar(text("SHOW server_version")),
                            "migration_heads": list(connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars()),
                            "tables": inventory(connection), "files": {},
                            "excluded": ["Storage file contents and local uploaded PDFs", "Project/API/SMTP/provider settings", "Database role passwords", "External encryption root keys"],
                        }
                        pg_tool("pg_dump", "--format=custom", "--snapshot", snapshot,
                                "--file", dump, "--no-password", engine=engine)
                validate_dump(dump, manifest["tables"])
                # Role definitions/grants are a recovery reference. Passwords for
                # DB roles are excluded; Auth user password hashes stay in the dump.
                pg_tool("pg_dumpall", "--roles-only", "--no-role-passwords", "--file", roles,
                        "--no-password", engine=engine)
                private_write(root / "recovery.json", json.dumps({
                    "app_settings": config,
                    "instructions": "Restore only into a separate project/database first. Preserve Auth user UUIDs and workspace IDs. Configure new project keys, Auth/SMTP/provider settings, ALLOWED_USER_IDS and LEGACY_REGISTER_OWNER_ID. See docs/register-backups.md. Never blindly replay managed role definitions into hosted Supabase.",
                }, indent=2).encode())
                for name in sorted(MEMBERS - {"manifest.json"}):
                    path = root / name
                    os.chmod(path, 0o600)
                    manifest["files"][name] = {"bytes": path.stat().st_size, "sha256": digest_file(path)}
                package = root / "database.zip"
                with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
                    for name in sorted(MEMBERS - {"manifest.json"}):
                        archive.write(root / name, name)
                    archive.writestr("manifest.json", json.dumps(manifest, indent=2))
                if package.stat().st_size > MAX_PLAINTEXT:
                    raise BackupError("Database backup exceeds the 256 MiB encrypted-package limit")
                destination.write(encryption.encrypt(package.read_bytes()))
                destination.flush()
                os.fsync(destination.fileno())
            # Check the actual ciphertext written to disk before calling it good.
            validate_database_archive(output, key)
            return manifest
        except BaseException:
            destination.close()
            output.unlink(missing_ok=True)
            raise


@contextmanager
def decrypted_archive(path, key):
    path = Path(path)
    try:
        if path.stat().st_size > MAX_ENCRYPTED:
            raise BackupError("Encrypted backup exceeds the supported size limit")
        encrypted = path.read_bytes()
    except FileNotFoundError as exc:
        raise BackupError("Backup archive not found. Check --archive and run from the project directory") from exc
    except (PermissionError, IsADirectoryError) as exc:
        raise BackupError("Backup archive is not a readable file. Check --archive and file permissions") from exc
    try:
        plaintext = cipher(key).decrypt(encrypted)
    except InvalidToken as exc:
        raise BackupError("Wrong encryption key or damaged encrypted backup") from exc
    if len(plaintext) > MAX_PLAINTEXT:
        raise BackupError("Decrypted backup exceeds the supported size limit")
    try:
        with zipfile.ZipFile(io.BytesIO(plaintext)) as archive:
            if len(archive.namelist()) != len(MEMBERS) or set(archive.namelist()) != MEMBERS:
                raise BackupError("Unexpected files in database backup")
            if sum(item.file_size for item in archive.infolist()) > MAX_PLAINTEXT:
                raise BackupError("Uncompressed backup exceeds the supported size limit")
            if archive.getinfo("manifest.json").file_size > 2 * 1024 * 1024:
                raise BackupError("Invalid database manifest size")
            manifest = json.loads(archive.read("manifest.json"))
            if manifest.get("format") != FORMAT or set(manifest.get("files", {})) != MEMBERS - {"manifest.json"}:
                raise BackupError("Unsupported database backup format")
            if not REQUIRED_TABLES.issubset(manifest.get("tables", {})):
                raise BackupError("Database backup lacks required application/Auth table inventory")
            for name, info in manifest["files"].items():
                if info["bytes"] != archive.getinfo(name).file_size:
                    raise BackupError("Database backup file size mismatch")
                if hashlib.sha256(archive.read(name)).hexdigest() != info["sha256"]:
                    raise BackupError("Database backup checksum mismatch")
            yield archive, manifest
    except (zipfile.BadZipFile, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("Invalid database backup package") from exc


def validate_database_archive(path, key):
    with decrypted_archive(path, key) as (archive, manifest), private_directory("policyatlas-check-") as root:
        dump = root / "database.dump"
        private_write(dump, archive.read("database.dump"))
        validate_dump(dump, manifest["tables"])
        return manifest


def unpack_database(path, directory, key):
    # No DB URL is accepted. This action cannot connect to/overwrite production.
    manifest = validate_database_archive(path, key)
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        with decrypted_archive(path, key) as (archive, _):
            for name in sorted(MEMBERS):
                private_write(directory / name, archive.read(name))
    except BaseException:
        for name in MEMBERS:
            (directory / name).unlink(missing_ok=True)
        directory.rmdir()
        raise
    return manifest


def upload_database(path, key, token, folder):
    validate_database_archive(path, key)
    name = "PolicyAtlas-database-" + datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ") + ".zip.fernet"
    return upload_backup_file(path, token, folder, name=name, properties={
        "policyatlas_backup": FORMAT, "workspace_id": "all", "encryption": "fernet",
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    keygen = sub.add_parser("keygen", help="Create a private encryption key; keep an offline copy")
    keygen.add_argument("--output", type=Path, required=True)
    export = sub.add_parser("export", help="Export every workspace and Auth; encrypted output only")
    export.add_argument("--output", type=Path, required=True)
    check = sub.add_parser("check")
    check.add_argument("--archive", type=Path, required=True)
    unpack = sub.add_parser("unpack", help="Decrypt into a new private folder; never restores a DB")
    unpack.add_argument("--archive", type=Path, required=True)
    unpack.add_argument("--output-dir", type=Path, required=True)
    sub.add_parser("run", help="Export, encrypt and upload the whole DB to the existing private Drive folder")
    args = parser.parse_args()
    engine = None
    try:
        if args.command == "keygen":
            args.output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            private_write(args.output, Fernet.generate_key() + b"\n")
            print("Encryption key saved privately. Keep an independent offline copy; the key was not printed.")
            return 0
        key = os.environ.get("BACKUP_ENCRYPTION_KEY", "").strip()
        cipher(key)
        if args.command == "check":
            manifest = validate_database_archive(args.archive, key)
        elif args.command == "unpack":
            manifest = unpack_database(args.archive, args.output_dir, key)
        elif args.command == "export":
            engine = environment_engine("BACKUP_DATABASE_URL")
            manifest = export_database(engine, args.output, key,
                                       app_config=recovery_config(os.environ.get("BACKUP_APP_CONFIG_JSON")))
        else:
            token = json.loads(os.environ.get("GOOGLE_DRIVE_TOKEN_JSON", "{}"))
            folder = os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")
            if not token or not folder:
                raise BackupError("Set GOOGLE_DRIVE_TOKEN_JSON and GOOGLE_DRIVE_FOLDER_ID")
            engine = environment_engine("BACKUP_DATABASE_URL")
            with private_directory("policyatlas-database-run-") as root:
                path = root / "database.zip.fernet"
                manifest = export_database(engine, path, key,
                                           app_config=recovery_config(os.environ.get("BACKUP_APP_CONFIG_JSON")))
                result = upload_database(path, key, token, folder)
                print("Verified encrypted Drive upload:", result["id"])
                if os.environ.get("BACKUP_RETENTION_ENABLED", "").lower() == "true":
                    print("Old full-database backups moved to Drive Trash:", prune_drive_backups(
                        token, folder, result["id"], workspace_id="all", backup_format=FORMAT,
                        filename_pattern=FILENAME_PATTERN,
                    ))
        print("Backup verified. Policies:", manifest["tables"]["public.policies"]["rows"],
              "Workspaces:", manifest["tables"]["public.workspaces"]["rows"],
              "Auth users:", manifest["tables"]["auth.users"]["rows"])
        return 0
    except BackupError as exc:
        print(f"Database backup error: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("Database backup failed. Check connection, permissions, PostgreSQL tools and Drive authorization. No credentials or database values were logged.", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
