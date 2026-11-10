import csv
import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import event, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Policy, PolicyMetadata
from app.register_backup import (
    FORMAT,
    BackupError,
    decode_cell,
    encode_cell,
    export_register,
    main,
    restore_register,
    retention_candidates,
    upload_to_drive,
    validate_archive,
)
from tests.pdf_factory import example


def rewrite_archive(path, transform):
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    transform(files)
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)


def update_csv(path, name, transform):
    def modify(files):
        rows = list(csv.reader(io.StringIO(files[name].decode())))
        transform(rows)
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        files[name] = output.getvalue().encode()
        manifest = json.loads(files["manifest.json"])
        manifest["tables"][name.removesuffix(".csv")]["sha256"] = hashlib.sha256(
            files[name]
        ).hexdigest()
        files["manifest.json"] = json.dumps(manifest).encode()

    rewrite_archive(path, modify)


@pytest.mark.parametrize(
    "value", ["", "000001", "\\N", "\\value", "\\\\N", 'a,"b"\nc', "தமிழ்", "=SUM(A1)", None]
)
def test_csv_cell_round_trip(value):
    assert decode_cell(encode_cell(value)) == value


@pytest.mark.integration
def test_complete_register_round_trip_preserves_text_flags_archive_and_versions(
    client, postgres_engine, tmp_path
):
    first = example("000001", address='Line 1,"flat"\nLine 2 தமிழ்', email=r"\N", mobile="00001234")
    client.post("/api/v1/policies", json={**first, "manual_status": "surrender"})
    client.post("/api/v1/policies", json=example("000002", f_code="", agent_code="OTHER"))
    client.delete("/api/v1/policies/000002?expected_version=1")
    with Session(postgres_engine) as session:
        metadata = session.get(PolicyMetadata, ("00000000-0000-0000-0000-000000000001", "000001"))
        metadata.version = 7
        metadata.created_from_commission_bill = metadata.updated_from_commission_bill = "yes"
        session.commit()
    before = client.get("/api/v1/policies?include_archived=true").json()["items"]
    path = tmp_path / "backup.zip"
    manifest = export_register(postgres_engine, path)
    assert manifest["tables"]["policies"]["rows"] == 2
    assert validate_archive(path) == manifest
    with zipfile.ZipFile(path) as archive:
        assert set(archive.namelist()) == {"policies.csv", "policy_metadata.csv", "manifest.json"}
        assert "last_import_id" not in archive.read("policy_metadata.csv").decode().splitlines()[0]
    # Existing data cannot be overwritten, even with the confirmation literal.
    with pytest.raises(BackupError, match="empty"):
        restore_register(postgres_engine, path, "RESTORE_EMPTY_REGISTER")
    assert client.get("/api/v1/policies?include_archived=true").json()["items"] == before
    with postgres_engine.begin() as connection:
        connection.execute(text("TRUNCATE policy_changes, policy_metadata, policies CASCADE"))
    restore_register(postgres_engine, path, "RESTORE_EMPTY_REGISTER")
    assert client.get("/api/v1/policies?include_archived=true").json()["items"] == before
    assert client.get("/api/v1/policies/000001/history").json()["items"] == []
    with pytest.raises(FileExistsError):
        export_register(postgres_engine, path)
    assert validate_archive(path) == manifest


@pytest.mark.integration
@pytest.mark.parametrize("old_head", ["0003", "0004", "0005", "0006"])
def test_legacy_csv_backups_remain_restorable_after_family_head_migration(client, postgres_engine, tmp_path, old_head):
    client.post("/api/v1/policies", json=example("000001"))
    path = tmp_path / "old-register.zip"
    export_register(postgres_engine, path)

    def older_manifest(files):
        manifest = json.loads(files["manifest.json"])
        manifest["migration_heads"] = [old_head]
        columns = manifest["tables"]["policy_metadata"]["columns"]
        rows = list(csv.reader(io.StringIO(files["policy_metadata.csv"].decode())))
        removed = ["fc_code"] + (["manual_status"] if old_head != "0006" else [])
        for field in removed:
            index = columns.index(field)
            columns.pop(index)
            for row in rows:
                row.pop(index)
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        files["policy_metadata.csv"] = output.getvalue().encode()
        manifest["tables"]["policy_metadata"]["sha256"] = hashlib.sha256(files["policy_metadata.csv"]).hexdigest()
        files["manifest.json"] = json.dumps(manifest).encode()

    rewrite_archive(path, older_manifest)
    with postgres_engine.begin() as connection:
        connection.execute(text("TRUNCATE policy_changes, policy_metadata, policies CASCADE"))
    restore_register(postgres_engine, path, "RESTORE_EMPTY_REGISTER")
    assert client.get("/api/v1/policies/000001").status_code == 200


@pytest.mark.integration
def test_export_uses_one_consistent_snapshot_during_concurrent_insert(
    client, postgres_engine, tmp_path
):
    client.post("/api/v1/policies", json=example("000001"))
    inserted = False

    def concurrent_write(connection, cursor, statement, parameters, context, executemany):
        nonlocal inserted
        if statement.startswith("SELECT policy_metadata.") and not inserted:
            inserted = True
            with postgres_engine.begin() as writer:
                writer.execute(insert(Policy), [example("000002")])
                writer.execute(insert(PolicyMetadata), [{"policy_number": "000002"}])

    event.listen(postgres_engine, "before_cursor_execute", concurrent_write)
    try:
        manifest = export_register(postgres_engine, tmp_path / "snapshot.zip")
    finally:
        event.remove(postgres_engine, "before_cursor_execute", concurrent_write)
    assert inserted
    assert (
        manifest["tables"]["policies"]["rows"] == manifest["tables"]["policy_metadata"]["rows"] == 1
    )
    assert client.get("/api/v1/policies").json()["total"] == 2


@pytest.mark.integration
@pytest.mark.parametrize("corruption", ["checksum", "schema", "orphan", "duplicate"])
def test_bad_backups_fail_without_partial_restoration(
    client, postgres_engine, tmp_path, corruption
):
    client.post("/api/v1/policies", json=example("000001"))
    path = tmp_path / "backup.zip"
    export_register(postgres_engine, path)
    with postgres_engine.begin() as connection:
        connection.execute(text("TRUNCATE policy_changes, policy_metadata, policies CASCADE"))
    if corruption == "checksum":
        rewrite_archive(
            path, lambda files: files.update({"policies.csv": files["policies.csv"] + b"corrupt"})
        )
    elif corruption == "schema":

        def change_schema(files):
            manifest = json.loads(files["manifest.json"])
            manifest["migration_heads"] = ["other"]
            files["manifest.json"] = json.dumps(manifest).encode()

        rewrite_archive(path, change_schema)
    elif corruption == "orphan":
        update_csv(path, "policy_metadata.csv", lambda rows: rows[1].__setitem__(0, "999999"))
    else:

        def duplicate(rows):
            rows.append(rows[1])

        update_csv(path, "policies.csv", duplicate)
    with pytest.raises((BackupError, IntegrityError)):
        restore_register(postgres_engine, path, "RESTORE_EMPTY_REGISTER")
    with postgres_engine.connect() as connection:
        assert connection.execute(select(Policy)).all() == []
        assert connection.execute(select(PolicyMetadata)).all() == []


@pytest.mark.integration
def test_drive_upload_refreshes_token_streams_and_verifies_hash(
    client, postgres_engine, tmp_path, monkeypatch
):
    path = tmp_path / "backup.zip"
    export_register(postgres_engine, path)
    calls = []

    def response(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if "oauth2.googleapis.com" in url:
            payload, headers = {"access_token": "test-access-token"}, {}
        elif method == "GET":
            payload, headers = (
                {"mimeType": "application/vnd.google-apps.folder", "trashed": False},
                {},
            )
        elif method == "POST":
            payload, headers = (
                {},
                {"Location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=test"},
            )
        else:
            assert hasattr(kwargs["content"], "read")
            data = kwargs["content"].read()
            assert data == path.read_bytes()
            payload, headers = (
                {
                    "id": "new-file",
                    "size": str(len(data)),
                    "md5Checksum": hashlib.md5(data).hexdigest(),
                },
                {},
            )
        return httpx.Response(
            200, json=payload, headers=headers, request=httpx.Request(method, url)
        )

    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: response("POST", url, **kwargs))
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: response("GET", url, **kwargs))
    monkeypatch.setattr(httpx, "put", lambda url, **kwargs: response("PUT", url, **kwargs))
    token = {
        "client_id": "test-id",
        "client_secret": "test-secret",
        "refresh_token": "test-refresh",
    }
    assert upload_to_drive(path, token, "test-folder")["id"] == "new-file"
    assert len(calls) == 4
    assert calls[0][2]["data"]["grant_type"] == "refresh_token"
    assert calls[2][2]["json"]["parents"] == ["test-folder"]


def test_retention_preserves_weekly_monthly_and_unrelated_files():
    files = []
    for index, timestamp in enumerate(
        [
            "2026-10-28",
            "2026-10-21",
            "2026-10-14",
            "2026-10-07",
            "2026-09-28",
            "2026-09-14",
            "2026-08-28",
            "2026-07-28",
            "2026-06-28",
        ]
    ):
        files.append(
            {
                "id": str(index),
                "name": f"PolicyAtlas-register-{timestamp}T00-00-00Z.zip",
                "createdTime": timestamp + "T00:00:00Z",
                "appProperties": {"policyatlas_backup": FORMAT},
            }
        )
    files.append({"id": "unrelated", "name": "personal.zip"})
    assert retention_candidates(files, now=datetime(2026, 10, 28, tzinfo=UTC)) == ["5", "8"]
    assert retention_candidates(
        files, now=datetime(2026, 10, 28, tzinfo=UTC), protected_id="8"
    ) == ["5"]


def test_cli_errors_do_not_print_database_passwords_or_token_contents(monkeypatch, capsys):
    monkeypatch.setenv("BACKUP_DATABASE_URL", "invalid://user:do-not-log-this-password@host/db")
    monkeypatch.setattr("sys.argv", ["register_backup", "export", "--output", "unused.zip"])
    assert main() == 1
    assert "do-not-log" not in capsys.readouterr().err
