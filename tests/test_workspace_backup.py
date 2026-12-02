import hashlib
import io
import json
import zipfile
from datetime import date, datetime
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from sqlalchemy import DateTime, event, insert, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Base, Membership, Policy, PolicyMetadata, UserProfile, Workspace
from app.workspace_backup import FORMAT, export_workspace_backup, main, read_workspace_backup
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import upload, workspace

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/backups/export"


@pytest.fixture
def administrator(client, accounts):
    client.app.state.settings.backup_admin_user_ids = ["alice"]
    for actor in ["alice", "bob"]:
        workspace(client, accounts, actor)
    return accounts("alice")


@pytest.fixture
def key():
    return Fernet.generate_key()


def payload(key, **selection):
    return {"encryption_key": key.decode(), **selection}


def read_response(response, key, tmp_path):
    assert response.status_code == 200, response.text
    path = tmp_path / "scoped.zip.fernet"
    path.write_bytes(response.content)
    manifest, files = read_workspace_backup(path, key)
    records = {name: [json.loads(line) for line in files[info["path"]].splitlines()]
               for name, info in manifest["tables"].items()}
    return path, manifest, records


def remove_columns(files, manifest, name, columns):
    """Build a genuine older schema layout, including its checksums."""
    info = manifest["tables"][name]
    rows = [json.loads(line) for line in files[info["path"]].splitlines()]
    for field in columns:
        info["columns"].remove(field)
        for row in rows:
            row.pop(field)
    data = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
    files[info["path"]] = data
    info["bytes"] = len(data)
    info["sha256"] = hashlib.sha256(data).hexdigest()


def test_scoped_backup_preserves_profile_details_and_approval(client, accounts, administrator, key, postgres_engine, tmp_path):
    with Session(postgres_engine) as session:
        profile = session.get(UserProfile, "bob")
        profile.full_name = "Bob Sample"
        profile.email = "bob@example.test"
        profile.mobile = "0001234567"
        profile.date_of_birth = date(1990, 1, 2)
        profile.agency_name = "Sample Agency"
        profile.reviewed_by = "alice"
        session.commit()
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    _, _, records = read_response(response, key, tmp_path)
    profile = records["user_profiles"][0]
    assert profile["full_name"] == "Bob Sample"
    assert profile["mobile"] == "0001234567"
    assert profile["date_of_birth"] == "1990-01-02"
    assert profile["status"] == "active" and profile["reviewed_by"] == "alice"


def test_admin_can_export_other_workspace_with_all_application_records(client, accounts, administrator, key, postgres_engine, tmp_path):
    targets = {}
    for actor in ["alice", "bob"]:
        targets[actor] = workspace(client, accounts, actor)
        item = upload(client, accounts(actor))
        assert client.post(f"/api/v1/imports/{item['import_id']}/commit", headers=accounts(actor), json={}).status_code == 200
    bob = targets["bob"]
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={
        "policy_number": "000007", "policy_holder": "தமிழ்\nBob", "mobile": "000987",
    }).status_code == 201
    assert client.delete("/api/v1/policies/000007?expected_version=1", headers=accounts("bob")).status_code == 200
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, workspace_id=bob))
    path, manifest, records = read_response(response, key, tmp_path)
    assert not zipfile.is_zipfile(path)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "PolicyAtlas-workspace-" in response.headers["content-disposition"]
    assert manifest["format"] == FORMAT and manifest["workspace_ids"] == [bob]
    assert set(records) == set(Base.metadata.tables)
    assert len(records["policies"]) == len(records["policy_metadata"]) == 2
    assert len(records["uploaded_files"]) == len(records["imports"]) == len(records["import_rows"]) == 1
    assert len(records["policy_changes"]) == 3
    assert [row["id"] for row in records["user_profiles"]] == ["bob"]
    for rows in records.values():
        assert all(row.get("workspace_id", bob) == bob for row in rows)
    archived = next(row for row in records["policies"] if row["policy_number"] == "000007")
    assert archived["policy_holder"] == "தமிழ்\nBob" and archived["mobile"] == "000987"
    archived_metadata = next(row for row in records["policy_metadata"] if row["policy_number"] == "000007")
    assert archived_metadata["deleted_at"] and archived_metadata["version"] == 2
    assert records["imports"][0]["id"] == next(row for row in records["policy_metadata"] if row["policy_number"] != "000007")["last_import_id"]
    with Session(postgres_engine) as session:
        for name in records:
            table = Base.metadata.tables[name]
            assert manifest["tables"][name]["columns"] == list(table.c.keys())
            if "workspace_id" in table.c:
                assert len(records[name]) == len(session.execute(select(table).where(table.c.workspace_id == bob)).all())


def test_user_backup_includes_all_owned_workspaces_and_related_profiles_not_shared_registers(client, accounts, administrator, key, postgres_engine, tmp_path):
    bob = workspace(client, accounts, "bob")
    alice = workspace(client, accounts, "alice")
    with Session(postgres_engine) as session:
        extra = Workspace(name="Bob old register")
        session.add_all([extra, UserProfile(id="carol")])
        session.flush()
        extra_id = extra.id
        session.add_all([
            Membership(workspace_id=extra_id, user_id="bob", role="owner"),
            Membership(workspace_id=extra_id, user_id="carol", role="viewer"),
            Membership(workspace_id=alice, user_id="bob", role="viewer"),
            Policy(workspace_id=extra_id, policy_number="EXTRA"),
            Policy(workspace_id=alice, policy_number="PRIVATE"),
        ])
        session.commit()
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    _, manifest, records = read_response(response, key, tmp_path)
    assert manifest["scope"] == "user_owned_workspaces"
    assert set(manifest["workspace_ids"]) == {bob, extra_id}
    assert {row["policy_number"] for row in records["policies"]} == {"EXTRA"}
    assert {row["id"] for row in records["user_profiles"]} == {"bob", "carol"}
    assert len(records["workspace_memberships"]) == 3


def test_exported_records_can_restore_policies_imports_and_history(client, accounts, administrator, key, postgres_engine, tmp_path):
    item = upload(client, accounts("bob"))
    assert client.post(f"/api/v1/imports/{item['import_id']}/commit", headers=accounts("bob"), json={}).status_code == 200
    assert client.patch("/api/v1/policies/000000001", headers=accounts("bob"), json={"expected_version": 1, "manual_status": "death_claim"}).status_code == 200
    before = client.get("/api/v1/policies/000000001", headers=accounts("bob")).json()
    choice = client.post("/api/v1/family-heads", headers=accounts("bob"), json={
        "policy_number": "000000001", "expected_version": before["metadata"]["version"],
        "expected_fc_code": before["fc_code"], "expected_head_revision": None,
    })
    assert choice.status_code == 200, choice.text
    before_history = client.get("/api/v1/policies/000000001/history", headers=accounts("bob")).json()
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    _, _, records = read_response(response, key, tmp_path)
    assert records["family_heads"][0]["policy_number"] == "000000001"
    # Replay only into the disposable test database with this app's migrations.
    with postgres_engine.begin() as connection:
        connection.execute(text("TRUNCATE workspaces, user_profiles CASCADE"))
        for table in Base.metadata.sorted_tables:
            rows = []
            for record in records[table.name]:
                rows.append({column.name: datetime.fromisoformat(record[column.name])
                             if isinstance(column.type, DateTime) and record[column.name] is not None
                             else record[column.name] for column in table.columns})
            if rows:
                connection.execute(insert(table), rows)
    assert client.get("/api/v1/policies/000000001", headers=accounts("bob")).json() == before
    assert client.get("/api/v1/policies/000000001/history", headers=accounts("bob")).json() == before_history
    assert client.get(f"/api/v1/imports/{item['import_id']}", headers=accounts("bob")).status_code == 200
    family = client.get("/api/v1/families", headers=accounts("bob")).json()["items"][0]
    assert family["family_head"]["revision"] == choice.json()["revision"]


@pytest.mark.parametrize("old_archive", [True, False])
def test_checker_accepts_missing_family_heads_only_for_pre_feature_archives(client, administrator, key, tmp_path, old_archive):
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(response.content))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    manifest["tables"].pop("family_heads")
    files.pop("data/family_heads.jsonl")
    if old_archive:
        manifest["migration_heads"] = ["0004"]
        remove_columns(files, manifest, "user_profiles", [name for name in manifest["tables"]["user_profiles"]["columns"] if name not in {"id", "created_at"}])
        manifest["tables"].pop("import_save_jobs")
        files.pop("data/import_save_jobs.jsonl")
        manifest["tables"].pop("register_backup_states")
        files.pop("data/register_backup_states.jsonl")
        remove_columns(files, manifest, "policy_metadata", ["manual_status", "fc_code"])
        remove_columns(files, manifest, "workspaces", ["last_fc_number"])
    files["manifest.json"] = json.dumps(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    path = tmp_path / "old-scoped.fernet"
    path.write_bytes(Fernet(key).encrypt(output.getvalue()))
    if old_archive:
        checked, _ = read_workspace_backup(path, key)
        assert checked == manifest
    else:
        with pytest.raises(ValueError, match="Unexpected files"):
            read_workspace_backup(path, key)


@pytest.mark.parametrize("head", ["0004", "0005", "0006", "0007"])
def test_scoped_metadata_status_column_is_optional_only_in_older_archives(client, accounts, administrator, key, tmp_path, head):
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={"policy_number": "OLD", "f_code": "F1"}).status_code == 201
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(response.content))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    manifest["migration_heads"] = [head]
    remove_columns(files, manifest, "user_profiles", [name for name in manifest["tables"]["user_profiles"]["columns"] if name not in {"id", "created_at"}])
    manifest["tables"].pop("import_save_jobs")
    files.pop("data/import_save_jobs.jsonl")
    manifest["tables"].pop("register_backup_states")
    files.pop("data/register_backup_states.jsonl")
    if head == "0004":
        manifest["tables"].pop("family_heads")
        files.pop("data/family_heads.jsonl")
    if head != "0007":
        remove_columns(files, manifest, "policy_metadata", ["fc_code"])
        remove_columns(files, manifest, "workspaces", ["last_fc_number"])
    info = manifest["tables"]["policy_metadata"]
    info["columns"].remove("manual_status")
    rows = [json.loads(line) for line in files[info["path"]].splitlines()]
    for row in rows:
        row.pop("manual_status")
    data = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
    files[info["path"]] = data
    info["bytes"] = len(data)
    info["sha256"] = hashlib.sha256(data).hexdigest()
    files["manifest.json"] = json.dumps(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    path = tmp_path / "older-metadata.fernet"
    path.write_bytes(Fernet(key).encrypt(output.getvalue()))
    if head in {"0006", "0007"}:
        with pytest.raises(ValueError, match="columns"):
            read_workspace_backup(path, key)
    else:
        checked, verified = read_workspace_backup(path, key)
        assert checked == manifest and verified[info["path"]] == files[info["path"]]


def test_exports_require_explicit_admin_permission_even_for_own_workspace(client, accounts, administrator, key):
    bob = workspace(client, accounts, "bob")
    body = payload(key, workspace_id=bob)
    assert client.post(ENDPOINT, headers={"Authorization": ""}, json=body).status_code == 401
    assert client.post(ENDPOINT, headers=accounts("outsider"), json=body).status_code == 403
    denied = client.post(ENDPOINT, headers=accounts("bob"), json=body)
    assert denied.status_code == 403 and "administrator" in denied.json()["detail"]
    client.app.state.settings.backup_admin_user_ids = []
    assert client.post(ENDPOINT, headers=administrator, json=body).status_code == 403


@pytest.mark.parametrize("head", ["0004", "0005", "0006", "0007"])
def test_fc_code_columns_are_optional_only_in_pre_fc_archives(client, accounts, administrator, key, tmp_path, head):
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={"policy_number": "OLD"}).status_code == 201
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(response.content))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    manifest["migration_heads"] = [head]
    remove_columns(files, manifest, "user_profiles", [name for name in manifest["tables"]["user_profiles"]["columns"] if name not in {"id", "created_at"}])
    manifest["tables"].pop("import_save_jobs")
    files.pop("data/import_save_jobs.jsonl")
    manifest["tables"].pop("register_backup_states")
    files.pop("data/register_backup_states.jsonl")
    remove_columns(files, manifest, "policy_metadata", ["fc_code"])
    remove_columns(files, manifest, "workspaces", ["last_fc_number"])
    if head in {"0004", "0005"}:
        remove_columns(files, manifest, "policy_metadata", ["manual_status"])
    if head == "0004":
        manifest["tables"].pop("family_heads")
        files.pop("data/family_heads.jsonl")
    files["manifest.json"] = json.dumps(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    path = tmp_path / "pre-fc.fernet"
    path.write_bytes(Fernet(key).encrypt(output.getvalue()))
    if head == "0007":
        with pytest.raises(ValueError, match="columns"):
            read_workspace_backup(path, key)
    else:
        checked, _ = read_workspace_backup(path, key)
        assert checked == manifest


@pytest.mark.parametrize("selection", [{}, {"workspace_id": str(uuid4()), "user_id": "bob"},
                                        {"workspace_id": "not-a-uuid"}, {"user_id": ""},
                                        {"user_id": "bob", "include_auth": True}])
def test_invalid_scope_is_rejected(client, administrator, key, selection):
    assert client.post(ENDPOINT, headers=administrator, json=payload(key, **selection)).status_code == 422


def test_unknown_targets_and_invalid_key_have_clear_errors(client, administrator, key):
    for selection in [{"workspace_id": str(uuid4())}, {"user_id": "not-registered"}]:
        assert client.post(ENDPOINT, headers=administrator, json=payload(key, **selection)).status_code == 404
    response = client.post(ENDPOINT, headers=administrator, json={"user_id": "bob", "encryption_key": "private-invalid-key"})
    assert response.status_code == 422 and "Fernet" in response.json()["detail"]
    assert "private-invalid-key" not in response.text


def test_export_tables_share_one_snapshot(client, administrator, key, postgres_engine):
    inserted = False

    def concurrent_write(connection, cursor, statement, parameters, context, executemany):
        nonlocal inserted
        if statement.startswith("SELECT policy_metadata.") and not inserted:
            inserted = True
            with postgres_engine.begin() as writer:
                writer.execute(insert(Policy), [{"policy_number": "LATE"}])
                writer.execute(insert(PolicyMetadata), [{"policy_number": "LATE"}])

    event.listen(postgres_engine, "before_cursor_execute", concurrent_write)
    try:
        _, manifest = export_workspace_backup(postgres_engine, key=key, user_id="alice")
    finally:
        event.remove(postgres_engine, "before_cursor_execute", concurrent_write)
    assert inserted
    assert manifest["tables"]["policies"]["rows"] == manifest["tables"]["policy_metadata"]["rows"] == 0


def test_size_bound_aborts_export(client, administrator, key, monkeypatch):
    monkeypatch.setattr("app.workspace_backup.MAX_BYTES", 10)
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    assert response.status_code == 413


def test_scoped_cli_checks_and_unpacks_private_files(client, administrator, key, tmp_path, monkeypatch, capsys):
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    path, manifest, _ = read_response(response, key, tmp_path)
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", key.decode())
    monkeypatch.setattr("sys.argv", ["workspace_backup", "check", "--archive", str(path)])
    assert main() == 0
    directory = tmp_path / "unpacked"
    monkeypatch.setattr("sys.argv", ["workspace_backup", "unpack", "--archive", str(path), "--output-dir", str(directory)])
    assert main() == 0
    assert json.loads((directory / "manifest.json").read_text()) == manifest
    assert directory.stat().st_mode & 0o777 == 0o700
    assert (directory / "data").stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in directory.rglob("*") if p.is_file())
    assert main() == 1
    assert "already exists" in capsys.readouterr().err
    with pytest.raises(ValueError, match="Wrong encryption key"):
        read_workspace_backup(path, Fernet.generate_key())


@pytest.mark.parametrize("corruption", ["checksum", "row_count", "unsafe_path"])
def test_scoped_checker_rejects_authenticated_invalid_packages(client, administrator, key, tmp_path, corruption):
    response = client.post(ENDPOINT, headers=administrator, json=payload(key, user_id="bob"))
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(response.content))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    if corruption == "checksum":
        files["data/policies.jsonl"] = b"altered\n"
    elif corruption == "row_count":
        manifest["tables"]["policies"]["rows"] += 1
    else:
        files["../outside"] = b"x"
    files["manifest.json"] = json.dumps(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    path = tmp_path / "invalid.fernet"
    path.write_bytes(Fernet(key).encrypt(output.getvalue()))
    with pytest.raises(ValueError):
        read_workspace_backup(path, key)


def test_backup_admin_configuration_is_explicit_and_approved():
    assert Settings(_env_file=None).backup_admin_user_ids == []
    assert Settings(_env_file=None, backup_admin_user_ids=["local-developer"]).backup_admin_user_ids == ["local-developer"]
    with pytest.raises(ValidationError, match="distinct"):
        Settings(_env_file=None, backup_admin_user_ids=["alice", "alice"])
    with pytest.raises(ValidationError, match="approved"):
        Settings(_env_file=None, auth_mode="supabase", allowed_user_ids=["bob"],
                 backup_admin_user_ids=["alice"], supabase_url="https://example.supabase.co")
