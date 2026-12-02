import hashlib
import io
import json
import os
import subprocess
import time
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import Settings
from app.database_backup import (
    FILENAME_PATTERN,
    FORMAT,
    MAX_ENCRYPTED,
    RECOVERY_KEYS,
    decrypted_archive,
    export_database,
    main,
    pg_tool,
    postgres_environment,
    recovery_config,
    unpack_database,
    upload_database,
    validate_database_archive,
    validate_dump,
)
from app.main import create_app
from app.models import (
    DEFAULT_WORKSPACE_ID,
    Membership,
    Policy,
    PolicyChange,
    PolicyMetadata,
    UserProfile,
    Workspace,
)
from app.register_backup import BackupError, retention_candidates
from app.workspaces import PERSONAL_WORKSPACE_NAMESPACE


@pytest.fixture
def empty_database(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires temporary PostgreSQL")
    # pgserver bundles an older server; use its matching clients for a real
    # round trip. Production and the scheduled workflow both use PostgreSQL 17.
    try:
        import pgserver

        tools = Path(pgserver.__file__).parent / "pginstall" / "bin"
        if tools.exists() and "policyatlas-postgres-" in url:
            monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ.get("PATH", ""))
    except ImportError:
        pass
    admin = create_engine(url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    engines = []

    def create():
        name = "backup_test_" + uuid.uuid4().hex
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        engine = create_engine(make_url(url).set(database=name), hide_parameters=True)
        engines.append((name, engine))
        return engine

    yield create
    for name, engine in reversed(engines):
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def source_database(empty_database):
    engine = empty_database()
    # Include migration functions/triggers, which create_all does not install.
    with engine.begin() as connection:
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        connection.execute(text("DELETE FROM workspaces"))
    alice, bob = [str(uuid.uuid4()) for _ in range(2)]
    first, second = DEFAULT_WORKSPACE_ID, str(uuid.uuid5(PERSONAL_WORKSPACE_NAMESPACE, bob))
    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA auth"))
        connection.execute(text("CREATE TABLE auth.users (id uuid PRIMARY KEY, email text, encrypted_password text)"))
        connection.execute(text("CREATE TABLE auth.identities (id uuid PRIMARY KEY, user_id uuid REFERENCES auth.users(id), provider text)"))
        for identity in [alice, bob]:
            connection.execute(text("INSERT INTO auth.users VALUES (:id, :email, :password)"), {
                "id": identity, "email": identity + "@example.test", "password": "synthetic-password-hash",
            })
            connection.execute(text("INSERT INTO auth.identities VALUES (:id, :user, 'email')"), {"id": str(uuid.uuid4()), "user": identity})
        # Future tables and other schemas must be captured automatically too.
        connection.execute(text("CREATE SCHEMA extra"))
        connection.execute(text("CREATE TABLE extra.future_settings (id int PRIMARY KEY, value text)"))
        connection.execute(text("INSERT INTO extra.future_settings VALUES (1, 'future data')"))
    with Session(engine) as session:
        session.add_all([Workspace(id=first, name="Alice"), Workspace(id=second, name="Bob"),
                         UserProfile(id=alice, status="active"), UserProfile(id=bob, status="active")])
        session.flush()
        session.add_all([Membership(workspace_id=first, user_id=alice, role="owner"),
                         Membership(workspace_id=second, user_id=bob, role="owner")])
        for workspace, name in [(first, "Alice"), (second, "Bob")]:
            session.add(Policy(workspace_id=workspace, policy_number="000123", policy_holder=name,
                               mobile="000987", fup_date="31/01/2026", mode="M"))
            session.flush()
            session.add(PolicyMetadata(workspace_id=workspace, policy_number="000123", version=3,
                                       created_from_commission_bill="yes"))
            session.add(PolicyChange(workspace_id=workspace, policy_number="000123", action="policy_deposit",
                                     changed_by=alice if workspace == first else bob,
                                     before={"fup_date": "31/12/2025"}, after={"fup_date": "31/01/2026"}))
        session.commit()
    return engine, alice, bob


@pytest.mark.integration
def test_encrypted_full_database_round_trip_preserves_accounts_mappings_and_isolation(source_database, empty_database, tmp_path):
    source, alice, bob = source_database
    key = Fernet.generate_key()
    path = tmp_path / "full.zip.fernet"
    manifest = export_database(source, path, key, app_config={"ALLOWED_USER_IDS": [alice, bob]})
    assert manifest["scope"] == "whole_database_all_workspaces_including_auth"
    assert manifest["tables"]["auth.users"]["rows"] == 2
    assert manifest["tables"]["public.policies"]["rows"] == 2
    assert manifest["tables"]["public.policy_changes"]["rows"] == 2
    assert manifest["tables"]["extra.future_settings"]["rows"] == 1
    assert validate_database_archive(path, key) == manifest
    assert not zipfile.is_zipfile(path)
    assert b"synthetic-password-hash" not in path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        export_database(source, path, key)
    directory = tmp_path / "unpacked"
    unpack_database(path, directory, key)
    assert directory.stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in directory.iterdir())
    assert json.loads((directory / "recovery.json").read_text())["app_settings"]["ALLOWED_USER_IDS"] == [alice, bob]
    with pytest.raises(FileExistsError):
        unpack_database(path, directory, key)
    target = empty_database()
    env = postgres_environment(target)
    env["PGOPTIONS"] = ""  # Only the disposable restore target is writable.
    result = subprocess.run(["pg_restore", "--single-transaction", "--exit-on-error", "--no-owner",
                             "--no-privileges", "--dbname", target.url.database, str(directory / "database.dump")],
                            env=env, capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    with target.connect() as connection:
        quote = connection.dialect.identifier_preparer.quote_identifier
        for name, info in manifest["tables"].items():
            schema, table = name.split(".", 1)
            assert connection.scalar(text(f"SELECT count(*) FROM {quote(schema)}.{quote(table)}")) == info["rows"]
        assert connection.execute(text("SELECT encrypted_password FROM auth.users ORDER BY id")).scalars().all() == ["synthetic-password-hash"] * 2
        assert connection.scalar(text("SELECT count(*) FROM auth.identities")) == 2
        assert connection.scalar(text("SELECT value FROM extra.future_settings")) == "future data"
        assert connection.scalar(text("SELECT count(*) FROM public.workspace_memberships")) == 2
    secret = "backup-restore-test-jwt-secret-at-least-32-bytes"
    settings = Settings(_env_file=None, app_env="test", database_url="postgresql://unused", auth_mode="supabase",
                        allowed_user_ids=[alice, bob], legacy_register_owner_id=alice,
                        supabase_url="https://example.supabase.co", supabase_jwt_secret=SecretStr(secret))
    with TestClient(create_app(settings, engine=target)) as client:
        for actor, name in [(alice, "Alice"), (bob, "Bob")]:
            token = jwt.encode({"sub": actor, "aud": "authenticated", "exp": int(time.time()) + 300,
                                "iss": "https://example.supabase.co/auth/v1"}, secret, algorithm="HS256")
            headers = {"Authorization": "Bearer " + token}
            policies = client.get("/api/v1/policies", headers=headers)
            assert policies.status_code == 200, policies.text
            assert policies.json()["total"] == 1
            policy = policies.json()["items"][0]
            assert policy["values"]["policy_holder"] == name
            assert policy["values"]["mobile"] == "000987"
            assert policy["metadata"]["version"] == 3
            assert policy["fc_code"] == "FC00001"
            history = client.get("/api/v1/policies/000123/history", headers=headers).json()["items"]
            assert len(history) == 1 and history[0]["changed_by"] == actor
            created = client.post("/api/v1/policies", headers=headers, json={"policy_number": "RESTORENEXT"})
            assert created.status_code == 201 and created.json()["fc_code"] == "FC00002"
    with pytest.raises(BackupError, match="Wrong encryption key"):
        validate_database_archive(path, Fernet.generate_key())
    path.write_bytes(path.read_bytes()[:-10] + b"corruption")
    with pytest.raises(BackupError, match="damaged"):
        validate_database_archive(path, key)


@pytest.mark.integration
def test_dump_and_inventory_share_snapshot_and_failure_removes_partial_file(source_database, tmp_path, monkeypatch):
    source, _, _ = source_database
    real_tool = pg_tool
    inserted = False

    def concurrent_insert(tool, *args, **kwargs):
        nonlocal inserted
        if tool == "pg_dump" and not inserted:
            inserted = True
            with source.begin() as connection:
                connection.execute(text("INSERT INTO extra.future_settings VALUES (2, 'concurrent')"))
        return real_tool(tool, *args, **kwargs)

    monkeypatch.setattr("app.database_backup.pg_tool", concurrent_insert)
    key = Fernet.generate_key()
    path = tmp_path / "snapshot.fernet"
    manifest = export_database(source, path, key)
    assert inserted and manifest["tables"]["extra.future_settings"]["rows"] == 1
    directory = tmp_path / "snapshot"
    unpack_database(path, directory, key)
    data = real_tool("pg_restore", "--data-only", "--table=future_settings", "--file=-", directory / "database.dump")
    assert b"future data" in data and b"concurrent" not in data

    def fail(*args, **kwargs):
        raise BackupError("Simulated pg_dump failure")

    monkeypatch.setattr("app.database_backup.pg_tool", fail)
    broken = tmp_path / "broken.fernet"
    with pytest.raises(BackupError, match="Simulated"):
        export_database(source, broken, key)
    assert not broken.exists()


@pytest.mark.integration
def test_old_manifest_accepts_partition_parent_but_rejects_missing_physical_table_data(source_database, tmp_path):
    source, _, _ = source_database
    with source.begin() as connection:
        connection.execute(text("CREATE TABLE extra.events (id int) PARTITION BY RANGE (id)"))
        connection.execute(text("CREATE TABLE extra.events_first PARTITION OF extra.events FOR VALUES FROM (0) TO (10)"))
        connection.execute(text("INSERT INTO extra.events VALUES (1)"))
        connection.execute(text("CREATE TABLE extra.empty_table (id int)"))
    key = Fernet.generate_key()
    path = tmp_path / "partitioned.fernet"
    manifest = export_database(source, path, key)
    assert manifest["tables"]["extra.events"] == {"rows": 1, "kind": "p"}
    assert manifest["tables"]["extra.events_first"] == {"rows": 1, "kind": "r"}
    with decrypted_archive(path, key) as (archive, legacy):
        for info in legacy["tables"].values():
            info.pop("kind")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as old_archive:
            for name in archive.namelist():
                old_archive.writestr(name, json.dumps(legacy).encode() if name == "manifest.json" else archive.read(name))
    old_path = tmp_path / "old-manifest.fernet"
    old_path.write_bytes(Fernet(key).encrypt(output.getvalue()))
    assert validate_database_archive(old_path, key) == legacy

    incomplete = tmp_path / "incomplete.dump"
    pg_tool("pg_dump", "--format=custom", "--exclude-table-data=extra.empty_table",
            "--file", incomplete, "--no-password", engine=source)
    with pytest.raises(BackupError, match="missing inventoried table data"):
        validate_dump(incomplete, legacy["tables"])


@pytest.mark.parametrize("is_directory", [False, True])
def test_cli_reports_missing_or_unreadable_archive_without_generic_service_error(tmp_path, monkeypatch, capsys, is_directory):
    path = tmp_path if is_directory else tmp_path / "missing.fernet"
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("sys.argv", ["database_backup", "check", "--archive", str(path)])
    assert main() == 1
    error = capsys.readouterr().err
    assert ("not a readable file" if is_directory else "archive not found") in error
    assert "Check --archive" in error
    assert "Drive authorization" not in error


def fake_package(key, transform=None):
    files = {"database.dump": b"PGDMPtest", "roles.sql": b"-- roles", "recovery.json": b"{}"}
    from app.database_backup import REQUIRED_TABLES

    manifest = {"format": FORMAT, "tables": {name: {"rows": 0} for name in REQUIRED_TABLES},
                "files": {name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in files.items()}}
    files["manifest.json"] = json.dumps(manifest).encode()
    if transform:
        transform(files)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return Fernet(key).encrypt(output.getvalue())


@pytest.mark.parametrize("corruption", ["checksum", "unexpected_file", "manifest"])
def test_authenticated_but_invalid_package_is_rejected(tmp_path, corruption):
    key = Fernet.generate_key()

    def modify(files):
        if corruption == "checksum":
            files["roles.sql"] = b"-- wrong"
        elif corruption == "unexpected_file":
            files["../escape"] = b"x"
        else:
            files["manifest.json"] = b"{}"

    path = tmp_path / "bad.fernet"
    path.write_bytes(fake_package(key, modify))
    with pytest.raises(BackupError), decrypted_archive(path, key):
        pass


def test_size_limit_and_credentials_never_reach_cli_output(tmp_path, monkeypatch, capsys):
    key = Fernet.generate_key()
    path = tmp_path / "huge.fernet"
    with path.open("wb") as stream:
        stream.truncate(MAX_ENCRYPTED + 1)
    with pytest.raises(BackupError, match="size limit"):
        validate_database_archive(path, key)
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", "secret-invalid-key")
    monkeypatch.setenv("BACKUP_DATABASE_URL", "invalid://user:private-db-password@host/db")
    monkeypatch.setattr("sys.argv", ["database_backup", "run"])
    assert main() == 1
    output = capsys.readouterr()
    assert "secret-invalid-key" not in output.err and "private-db-password" not in output.err


def test_tool_errors_are_redacted_and_password_is_environment_only(monkeypatch):
    engine = create_engine("postgresql+psycopg://user:private-db-password@host/db?sslmode=require")

    def run(args, **kwargs):
        assert "private-db-password" not in str(args)
        assert kwargs["env"]["PGPASSWORD"] == "private-db-password"
        assert "default_transaction_read_only=on" in kwargs["env"]["PGOPTIONS"]
        return subprocess.CompletedProcess(args, 1, b"", b"permission denied private-db-password")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(BackupError, match="lacks permission") as error:
        pg_tool("pg_dump", "--no-password", engine=engine)
    assert "private-db-password" not in str(error.value)


def test_recovery_config_never_accepts_credentials():
    assert "ALLOWED_USER_IDS" in RECOVERY_KEYS
    assert recovery_config('{"LEGACY_REGISTER_OWNER_ID":"owner"}') == {"LEGACY_REGISTER_OWNER_ID": "owner"}
    with pytest.raises(BackupError, match="unsupported"):
        recovery_config('{"SUPABASE_SECRET_KEY":"secret"}')


def test_legacy_run_delegates_to_whole_database_backup(monkeypatch):
    from app.register_backup import main as legacy_main

    monkeypatch.setattr("sys.argv", ["register_backup", "run"])
    monkeypatch.setattr("app.database_backup.main", lambda: 42)
    assert legacy_main() == 42


def test_full_database_retention_never_touches_legacy_or_other_workspace_backups():
    files = [{"id": str(i), "createdTime": f"2026-11-0{i + 1}T00:00:00Z",
              "name": f"PolicyAtlas-database-2026-11-0{i + 1}T00-00-00Z.zip.fernet",
              "appProperties": {"policyatlas_backup": FORMAT, "workspace_id": "all"}} for i in range(6)]
    files.extend([{**files[0], "id": "legacy", "appProperties": {"policyatlas_backup": "policyatlas-register-v1"}},
                  {**files[0], "id": "other", "appProperties": {"policyatlas_backup": FORMAT, "workspace_id": "other"}}])
    assert retention_candidates(files, now=datetime(2026, 11, 7, tzinfo=UTC), workspace_id="all",
                                backup_format=FORMAT, filename_pattern=FILENAME_PATTERN, protected_id="0") == ["1"]


def test_encrypted_upload_is_verified_and_tagged_without_plaintext(tmp_path, monkeypatch):
    key = Fernet.generate_key()
    path = tmp_path / "encrypted.fernet"
    path.write_bytes(fake_package(key))
    monkeypatch.setattr("app.database_backup.validate_dump", lambda *args: None)
    calls = []

    def http(method, url, **kwargs):
        calls.append((method, kwargs))
        headers = {}
        if "oauth2.googleapis.com" in url:
            payload = {"access_token": "synthetic-token"}
        elif method == "GET":
            payload = {"mimeType": "application/vnd.google-apps.folder", "trashed": False}
        elif method == "POST":
            payload = {}
            headers = {"Location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=test"}
        else:
            data = kwargs["content"].read()
            assert data == path.read_bytes() and not data.startswith(b"PK")
            payload = {"id": "verified", "size": str(len(data)), "md5Checksum": hashlib.md5(data).hexdigest()}
        return httpx.Response(200, json=payload, headers=headers, request=httpx.Request(method, url))

    for method in ["post", "get", "put"]:
        monkeypatch.setattr(httpx, method, lambda url, _method=method.upper(), **kwargs: http(_method, url, **kwargs))
    token = {"client_id": "client", "client_secret": "secret", "refresh_token": "refresh"}
    assert upload_database(path, key, token, "folder")["id"] == "verified"
    metadata = calls[2][1]["json"]
    assert metadata["appProperties"]["policyatlas_backup"] == FORMAT
    assert metadata["appProperties"]["workspace_id"] == "all"
    assert metadata["name"].endswith(".zip.fernet")
