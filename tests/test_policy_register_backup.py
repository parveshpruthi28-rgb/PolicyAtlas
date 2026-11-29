import csv
import hashlib
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session

from app.daily_register_backup import (
    daily_retention_candidates,
    ensure_folder,
    record_state,
    run_daily_backups,
)
from app.models import Membership, Policy, PolicyMetadata, RegisterBackupState, Workspace
from app.policy_register_backup import FORMAT, export_policy_register, read_policy_register
from tests.pdf_factory import example
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

BASE = "/api/v1/register-backups"
pytestmark = pytest.mark.integration


def archive_upload(client, content, headers=None, *, restore=False, sha=None, replace=False, revision=None, confirmation=None, restart=False):
    return client.post(
        BASE + ("/restore" if restore else "/preview"),
        headers=headers,
        files={"file": ("register.zip", content, "application/zip")},
        data={
            "expected_sha256": sha or hashlib.sha256(content).hexdigest(),
            "confirmation": confirmation or ("REPLACE_EXISTING_REGISTER" if replace else "RESTORE_EMPTY_REGISTER"),
            **({"replace_existing": "true"} if replace else {}),
            **({"restart_fc_codes": str(restart).lower()} if restart is not None else {}),
            **({"expected_register_revision": revision} if revision else {}),
        }
        if restore
        else {},
    )


def change_archive(content, *, table=None, mutate=None, manifest_change=None):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])
    if table:
        rows = list(csv.reader(io.StringIO(files[f"{table}.csv"].decode())))
        mutate(rows)
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        files[f"{table}.csv"] = output.getvalue().encode()
        manifest["tables"][table]["sha256"] = hashlib.sha256(files[f"{table}.csv"]).hexdigest()
        manifest["tables"][table]["rows"] = len(rows) - 1
    if manifest_change:
        manifest_change(manifest, files)
    files["manifest.json"] = json.dumps(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def seed_family(client, postgres_engine, headers=None):
    own_id = client.get("/api/v1/workspaces", headers=headers).json()["items"][0]["id"]
    with postgres_engine.begin() as connection:
        connection.execute(
            update(Workspace).where(Workspace.id == own_id).values(last_fc_number=41)
        )
    for number in ("000001", "000002", "000003"):
        response = client.post(
            "/api/v1/policies",
            headers=headers,
            json={
                **example(number, address='Flat,"A"\nதமிழ்', email=r"\N", mobile="000987"),
                "base_premium": "00100.50",
                "total_premium": "00118.59",
                "neft": "YES",
                "fc_code": None if number == "000001" else "FC00042",
                "manual_status": "surrender" if number == "000002" else None,
            },
        )
        assert response.status_code == 201, response.text
    assert (
        client.delete("/api/v1/policies/000003?expected_version=1", headers=headers).status_code
        == 200
    )
    response = client.post(
        "/api/v1/family-heads",
        headers=headers,
        json={
            "policy_number": "000001",
            "expected_version": 1,
            "expected_fc_code": "FC00042",
            "expected_head_revision": None,
        },
    )
    assert response.status_code == 200, response.text
    own_id = client.get("/api/v1/workspaces", headers=headers).json()["items"][0]["id"]
    with postgres_engine.begin() as connection:
        connection.execute(
            update(Workspace).where(Workspace.id == own_id).values(last_fc_number=800)
        )
        connection.execute(
            update(PolicyMetadata)
            .where(PolicyMetadata.workspace_id == own_id)
            .values(
                version=9, created_from_commission_bill="yes", updated_from_commission_bill="yes"
            )
        )
    return own_id


def test_download_preview_and_restore_round_trip_all_values_and_family_counter(
    client, accounts, postgres_engine
):
    source = seed_family(client, postgres_engine, accounts("alice"))
    target = workspace(client, accounts, "bob")
    downloaded = client.get(BASE + "/download?agent_code=not-present", headers=accounts("alice"))
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["cache-control"] == "no-store"
    manifest, before = read_policy_register(downloaded.content)
    assert manifest["workspace"]["last_fc_number"] == 800
    preview = archive_upload(client, downloaded.content, accounts("bob"))
    assert preview.status_code == 200, preview.text
    assert {
        key: preview.json()[key] for key in ("policies", "archived", "family_heads", "can_restore")
    } == {"policies": 3, "archived": 1, "family_heads": 1, "can_restore": True}
    assert client.get("/api/v1/policies", headers=accounts("bob")).json()["total"] == 0
    restored = archive_upload(
        client, downloaded.content, accounts("bob"), restore=True, sha=preview.json()["sha256"]
    )
    assert restored.status_code == 200, restored.text
    assert restored.json() == {"restored_policies": 3, "restored_family_heads": 1}
    _, after = read_policy_register(client.get(BASE + "/download", headers=accounts("bob")).content)
    assert after == before
    assert (
        client.get("/api/v1/policies/000001/history", headers=accounts("bob")).json()["items"] == []
    )
    assert (
        client.get("/api/v1/policies?include_archived=true", headers=accounts("alice")).json()[
            "total"
        ]
        == 3
    )
    next_policy = client.post(
        "/api/v1/policies", headers=accounts("bob"), json={"policy_number": "NEXT"}
    )
    assert next_policy.json()["fc_code"] == "FC00801"
    assert source != target


@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("restart", [True, None])
def test_restart_fc_codes_preserves_families_heads_and_values(client, accounts, postgres_engine, replace, restart):
    seed_family(client, postgres_engine, accounts("alice"))
    assert client.post("/api/v1/policies", headers=accounts("alice"), json={"policy_number": "ARCHIVED_FAMILY"}).status_code == 201
    assert client.delete("/api/v1/policies/ARCHIVED_FAMILY?expected_version=1", headers=accounts("alice")).status_code == 200
    target_id = workspace(client, accounts, "bob")
    if replace:
        seed_family(client, postgres_engine, accounts("bob"))
    with postgres_engine.begin() as connection:
        connection.execute(update(Workspace).where(Workspace.id == target_id).values(last_fc_number=900))
    content = client.get(BASE + "/download", headers=accounts("alice")).content
    _, before = read_policy_register(content)
    reviewed = archive_upload(client, content, accounts("bob")).json()
    assert reviewed["fc_families"] == 2
    result = archive_upload(client, content, accounts("bob"), restore=True, replace=replace,
                            revision=reviewed["register_revision"], restart=restart)
    assert result.status_code == 200, result.text
    manifest, after = read_policy_register(client.get(BASE + "/download", headers=accounts("bob")).content)
    assert manifest["workspace"]["last_fc_number"] == 2
    assert after["policies"] == before["policies"]
    assert {row["policy_number"]: row["fc_code"] for row in after["policy_metadata"]} == {
        "000001": "FC00001", "000002": "FC00001", "000003": "FC00001", "ARCHIVED_FAMILY": "FC00002",
    }
    for original, restored in zip(before["policy_metadata"], after["policy_metadata"], strict=True):
        assert {k: v for k, v in original.items() if k != "fc_code"} == {k: v for k, v in restored.items() if k != "fc_code"}
    head = after["families"][0]
    assert head == {**before["families"][0], "f_code": "FC00001", "f_code_key": hashlib.sha256(b"FC00001").hexdigest()}
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={"policy_number": "NEXT"}).json()["fc_code"] == "FC00003"
    assert read_policy_register(client.get(BASE + "/download", headers=accounts("alice")).content)[1] == before


def test_restart_empty_backup_resets_counter(client, accounts, postgres_engine):
    content = client.get(BASE + "/download", headers=accounts("alice")).content
    seed_family(client, postgres_engine, accounts("bob"))
    reviewed = archive_upload(client, content, accounts("bob")).json()
    result = archive_upload(client, content, accounts("bob"), restore=True, replace=True,
                            revision=reviewed["register_revision"], restart=True)
    assert result.status_code == 200, result.text
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={"policy_number": "FIRST"}).json()["fc_code"] == "FC00001"


def test_restore_rechecks_emptiness_and_review_hash_and_never_overwrites(client):
    content = client.get(BASE + "/download").content
    preview = archive_upload(client, content).json()
    assert client.post("/api/v1/policies", json=example("EXISTING")).status_code == 201
    response = archive_upload(client, content, restore=True)
    assert response.status_code == 409 and "empty" in response.text
    blocked = archive_upload(client, content).json()
    assert blocked["can_restore"] is False
    response = archive_upload(client, content, restore=True, sha="0" * 64)
    assert response.status_code == 409 and "changed after review" in response.text
    assert preview["can_restore"] is True
    assert client.get("/api/v1/policies").json()["total"] == 1


def test_confirmed_replacement_restores_all_rows_and_only_deletes_the_target_register(client, accounts, postgres_engine):
    seed_family(client, postgres_engine, accounts("alice"))
    target_id = seed_family(client, postgres_engine, accounts("bob"))
    content = client.get(BASE + "/download", headers=accounts("alice")).content
    _, source = read_policy_register(content)
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={"policy_number": "OBSOLETE"}).status_code == 201
    reviewed = archive_upload(client, content, accounts("bob")).json()
    assert reviewed['existing_policies'] == 4 and reviewed['existing_archived'] == 1
    assert reviewed['existing_family_heads'] == 1 and reviewed['existing_changes'] > 0
    result = archive_upload(client, content, accounts("bob"), restore=True, replace=True, revision=reviewed['register_revision'])
    assert result.status_code == 200, result.text
    _, restored = read_policy_register(client.get(BASE + "/download", headers=accounts("bob")).content)
    assert restored == source
    _, untouched = read_policy_register(client.get(BASE + "/download", headers=accounts("alice")).content)
    assert untouched == source
    assert client.get("/api/v1/policies/000001/history", headers=accounts("bob")).json()['items'] == []
    assert client.get("/api/v1/policies/000001/history", headers=accounts("alice")).json()['items']
    with postgres_engine.connect() as connection:
        assert connection.scalar(select(Workspace.last_fc_number).where(Workspace.id == target_id)) == 801
    assert client.post("/api/v1/policies", headers=accounts("bob"), json={"policy_number": "NEXT"}).json()['fc_code'] == 'FC00802'


@pytest.mark.parametrize('change', ['new_policy', 'edit', 'archive', 'family_head'])
def test_replacement_rejects_register_changes_since_preview(client, postgres_engine, change):
    seed_family(client, postgres_engine)
    content = client.get(BASE + '/download').content
    reviewed = archive_upload(client, content).json()
    if change == 'new_policy':
        assert client.post('/api/v1/policies', json={'policy_number': 'NEW'}).status_code == 201
    elif change == 'edit':
        assert client.patch('/api/v1/policies/000001', json={'expected_version': 9, 'values': {'mobile': 'CHANGED'}}).status_code == 200
    elif change == 'archive':
        assert client.delete('/api/v1/policies/000001?expected_version=9').status_code == 200
    else:
        revision = client.get('/api/v1/families?search=FC00042').json()['items'][0]['family_head']['revision']
        assert client.post('/api/v1/family-heads', json={'policy_number': '000002', 'expected_version': 9, 'expected_fc_code': 'FC00042', 'expected_head_revision': revision}).status_code == 200
    _, before = read_policy_register(client.get(BASE + '/download').content)
    response = archive_upload(client, content, restore=True, replace=True, revision=reviewed['register_revision'])
    assert response.status_code == 409 and 'changed after review' in response.text
    assert read_policy_register(client.get(BASE + '/download').content)[1] == before


def test_replacement_requires_explicit_confirmation_and_a_reviewed_register(client, postgres_engine):
    seed_family(client, postgres_engine)
    content = client.get(BASE + '/download').content
    reviewed = archive_upload(client, content).json()
    _, before = read_policy_register(content)
    for kwargs in [
        {'replace': True},
        {'replace': True, 'revision': reviewed['register_revision'], 'confirmation': 'RESTORE_EMPTY_REGISTER'},
        {'replace': False, 'revision': reviewed['register_revision'], 'confirmation': 'REPLACE_EXISTING_REGISTER'},
    ]:
        response = archive_upload(client, content, restore=True, **kwargs)
        assert response.status_code == 422, response.text
    assert read_policy_register(client.get(BASE + '/download').content)[1] == before


def test_replacement_validates_zip_and_hash_before_deleting_anything(client, postgres_engine):
    seed_family(client, postgres_engine)
    content = client.get(BASE + '/download').content
    reviewed = archive_upload(client, content).json()
    _, before = read_policy_register(content)
    for archive, sha in [(b'bad zip', None), (content, '0' * 64)]:
        result = archive_upload(client, archive, restore=True, replace=True, revision=reviewed['register_revision'], sha=sha)
        assert result.status_code == 409, result.text
    assert read_policy_register(client.get(BASE + '/download').content)[1] == before


@pytest.mark.parametrize("restart", [False, True])
def test_replacement_rolls_back_deletion_and_restoration_when_insert_fails(client, postgres_engine, restart):
    seed_family(client, postgres_engine)
    content = client.get(BASE + '/download').content
    reviewed = archive_upload(client, content).json()
    _, before = read_policy_register(content)
    history = client.get('/api/v1/policies/000001/history').json()

    def fail(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith('INSERT INTO family_heads'):
            raise RuntimeError('injected restore failure')

    event.listen(postgres_engine, 'before_cursor_execute', fail)
    try:
        result = archive_upload(client, content, restore=True, replace=True, revision=reviewed['register_revision'], restart=restart)
        assert result.status_code == 500
    finally:
        event.remove(postgres_engine, 'before_cursor_execute', fail)
    assert read_policy_register(client.get(BASE + '/download').content)[1] == before
    assert client.get('/api/v1/policies/000001/history').json() == history
    assert read_policy_register(client.get(BASE + '/download').content)[0]['workspace']['last_fc_number'] == 800


def test_only_one_concurrent_replacement_can_commit(client, postgres_engine):
    seed_family(client, postgres_engine)
    content = client.get(BASE + '/download').content
    reviewed = archive_upload(client, content).json()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: archive_upload(
            client, content, restore=True, replace=True, revision=reviewed['register_revision'],
        ).status_code, range(2)))
    assert sorted(results) == [200, 409]
    assert client.get('/api/v1/policies?include_archived=true').json()['total'] == 3


@pytest.mark.parametrize(
    "corruption",
    [
        "checksum",
        "duplicate",
        "metadata",
        "family",
        "counter",
        "version",
        "timestamp",
        "paths",
        "format",
        "columns",
        "manifest_type",
    ],
)
def test_invalid_archives_fail_preview_and_commit_without_partial_writes(
    client, postgres_engine, corruption
):
    own_id = seed_family(client, postgres_engine)
    content = client.get(BASE + "/download").content
    if corruption in {"duplicate", "metadata", "family", "version", "timestamp"}:
        table = {
            "duplicate": "policies",
            "metadata": "policy_metadata",
            "family": "families",
            "version": "policy_metadata",
            "timestamp": "policy_metadata",
        }[corruption]

        def mutate(rows):
            if corruption == "duplicate":
                rows.append(rows[1])
            else:
                field, value = {
                    "metadata": ("policy_number", "UNKNOWN"),
                    "family": ("f_code", "FC00099"),
                    "version": ("version", "-2"),
                    "timestamp": ("created_at", "2026-01-01"),
                }[corruption]
                rows[1][rows[0].index(field)] = value

        content = change_archive(content, table=table, mutate=mutate)
    else:

        def modify(manifest, files):
            if corruption == "checksum":
                files["policies.csv"] += b"bad"
            elif corruption == "counter":
                manifest["workspace"]["last_fc_number"] = 0
            elif corruption == "paths":
                files["../outside"] = b"unsafe"
            elif corruption == "format":
                manifest["format"] = "other"
            elif corruption == "columns":
                manifest["tables"]["policies"]["columns"] = []
            else:
                manifest["tables"] = []

        content = change_archive(content, manifest_change=modify)
    client.request(
        "DELETE",
        "/api/v1/maintenance/policies",
        json={"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 3},
    )
    assert archive_upload(client, content).status_code == 422
    assert archive_upload(client, content, restore=True).status_code == 409
    with postgres_engine.connect() as connection:
        assert (
            connection.scalar(select(Workspace.last_fc_number).where(Workspace.id == own_id)) == 0
        )
        assert connection.execute(select(Policy)).all() == []


def test_backup_permissions_and_status_are_scoped_to_owner(client, accounts, postgres_engine):
    alice = workspace(client, accounts, "alice")
    bob = workspace(client, accounts, "bob")
    record_state(
        postgres_engine,
        alice,
        last_attempt_at=datetime.now(UTC),
        status="failed",
        error_message="Alice only",
    )
    assert (
        client.get(BASE + "/status", headers=accounts("alice")).json()["error_message"]
        == "Alice only"
    )
    assert client.get(BASE + "/status", headers=accounts("bob")).json()["error_message"] is None
    assert client.get(BASE + "/download", headers=accounts("bob", alice)).status_code == 403
    assert client.get(BASE + "/download", headers={"Authorization": ""}).status_code == 401
    with postgres_engine.begin() as connection:
        connection.execute(
            update(Membership).where(Membership.workspace_id == bob).values(role="editor")
        )
    assert client.get(BASE + "/download", headers=accounts("bob")).status_code == 403
    assert archive_upload(client, b"bad", accounts("bob")).status_code == 403
    assert archive_upload(client, b"bad", accounts("bob"), restore=True).status_code == 403


def test_restore_transaction_rolls_back_database_failure(client, postgres_engine):
    seed_family(client, postgres_engine)
    content = client.get(BASE + "/download").content
    client.request(
        "DELETE",
        "/api/v1/maintenance/policies",
        json={"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 3},
    )

    def fail(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO family_heads"):
            raise RuntimeError("injected database failure")

    event.listen(postgres_engine, "before_cursor_execute", fail)
    try:
        assert archive_upload(client, content, restore=True).status_code == 500
    finally:
        event.remove(postgres_engine, "before_cursor_execute", fail)
    assert client.get("/api/v1/policies?include_archived=true").json()["total"] == 0


def test_concurrent_restore_only_one_commits(client, postgres_engine):
    seed_family(client, postgres_engine)
    content = client.get(BASE + "/download").content
    client.request(
        "DELETE",
        "/api/v1/maintenance/policies",
        json={"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 3},
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                lambda _: archive_upload(client, content, restore=True).status_code, range(2)
            )
        )
    assert sorted(results) == [200, 409]
    assert client.get("/api/v1/policies?include_archived=true").json()["total"] == 3


def test_export_snapshot_keeps_fc_counter_consistent_with_metadata(client, postgres_engine):
    seed_family(client, postgres_engine)
    inserted = False

    def concurrent(connection, cursor, statement, parameters, context, executemany):
        nonlocal inserted
        if statement.startswith("SELECT policies.") and not inserted:
            inserted = True
            assert (
                client.post("/api/v1/policies", json={"policy_number": "LATER"}).status_code == 201
            )

    event.listen(postgres_engine, "before_cursor_execute", concurrent)
    try:
        content, manifest = export_policy_register(
            postgres_engine, client.get("/api/v1/workspaces").json()["items"][0]["id"]
        )
    finally:
        event.remove(postgres_engine, "before_cursor_execute", concurrent)
    assert inserted and manifest["workspace"]["last_fc_number"] == 800
    assert len(read_policy_register(content)[1]["policies"]) == 3


def test_daily_job_isolates_workspaces_continues_failure_and_preserves_last_success(
    client, accounts, postgres_engine, monkeypatch
):
    alice = seed_family(client, postgres_engine, accounts("alice"))
    bob = workspace(client, accounts, "bob")
    old_success = datetime(2026, 1, 1, tzinfo=UTC)
    record_state(
        postgres_engine,
        alice,
        last_attempt_at=old_success,
        last_success_at=old_success,
        status="success",
    )
    monkeypatch.setattr("app.daily_register_backup.google_access_token", lambda token: "test")
    folders, uploads, pruned = [], [], []

    def folder(headers, parent, identity, name):
        folders.append(identity)
        return identity

    def upload(path, token, folder, **kwargs):
        manifest, records = read_policy_register(path.read_bytes())
        uploads.append((manifest["workspace"]["id"], len(records["policies"])))
        if folder == alice:
            raise httpx.ConnectError("secret-do-not-log")
        return {"id": "verified-file"}

    monkeypatch.setattr("app.daily_register_backup.ensure_folder", folder)
    monkeypatch.setattr("app.daily_register_backup.upload_backup_file", upload)
    monkeypatch.setattr(
        "app.daily_register_backup.prune_daily_backups", lambda *args: pruned.append(args)
    )
    assert run_daily_backups(postgres_engine, {}, "drive-root") == 1
    assert set(uploads) == {(alice, 3), (bob, 0)}
    assert folders.count("root") == 1
    assert len(pruned) == 1 and pruned[0][2] == bob
    with Session(postgres_engine) as session:
        failed = session.get(RegisterBackupState, alice)
        assert failed.status == "failed" and failed.last_success_at == old_success
        assert "secret" not in failed.error_message
        succeeded = session.get(RegisterBackupState, bob)
        assert succeeded.status == "success" and succeeded.drive_file_id == "verified-file"


def test_retention_preserves_distinct_days_months_and_other_workspaces():
    now = datetime(2026, 11, 20, tzinfo=UTC)
    files = []
    for index in range(450):
        date = now - timedelta(days=index)
        files.append(
            {
                "id": f"id-{index}",
                "name": f"PolicyAtlas-register-{date:%Y-%m-%dT%H-%M-%SZ}.zip",
                "createdTime": date.isoformat(),
                "appProperties": {"policyatlas_backup": FORMAT, "workspace_id": "workspace"},
            }
        )
    files += [
        {**files[0], "id": "same-day-older", "createdTime": (now - timedelta(hours=1)).isoformat()},
        {
            **files[-1],
            "id": "other-workspace",
            "appProperties": {"policyatlas_backup": FORMAT, "workspace_id": "other"},
        },
        {"id": "unrelated", "name": "personal.zip"},
    ]
    candidates = daily_retention_candidates(files, "workspace", "id-449", now=now)
    assert all(f"id-{index}" not in candidates for index in range(30))
    assert "same-day-older" in candidates and "id-449" not in candidates
    assert "other-workspace" not in candidates and "unrelated" not in candidates
    kept = [item for item in files[:450] if item["id"] not in candidates]
    assert (
        len({item["createdTime"][:7] for item in kept}) == 14
    )  # current, 12 previous, protected oldest


def test_folder_is_reused_by_tag_without_changing_permissions(monkeypatch):
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        data = (
            {"mimeType": "application/vnd.google-apps.folder", "trashed": False}
            if url.endswith("/parent")
            else {"files": [{"id": "existing-folder"}]}
        )
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    assert ensure_folder({}, "parent", "workspace-id", "New display name") == "existing-folder"
    assert "'parent' in parents" in calls[1][1]["params"]["q"]
    assert "workspace-id" in calls[1][1]["params"]["q"]


def test_daily_retention_failure_keeps_verified_success_and_file_id(
    client, postgres_engine, monkeypatch
):
    own_id = client.get("/api/v1/workspaces").json()["items"][0]["id"]
    monkeypatch.setattr("app.daily_register_backup.google_access_token", lambda token: "test")
    monkeypatch.setattr("app.daily_register_backup.ensure_folder", lambda *args: "folder")
    monkeypatch.setattr(
        "app.daily_register_backup.upload_backup_file",
        lambda *args, **kwargs: {"id": "good-backup"},
    )

    def fail(*args):
        raise httpx.ConnectError("private Google token must not appear")

    monkeypatch.setattr("app.daily_register_backup.prune_daily_backups", fail)
    assert run_daily_backups(postgres_engine, {}, "root") == 1
    with Session(postgres_engine) as session:
        state = session.get(RegisterBackupState, own_id)
        assert state.status == "warning" and state.last_success_at is not None
        assert state.drive_file_id == "good-backup" and "retention" in state.error_message


def test_folder_creation_is_tagged_under_parent_and_checks_unavailable_parent(monkeypatch):
    created = []

    def get(url, **kwargs):
        payload = (
            {"mimeType": "application/vnd.google-apps.folder", "trashed": False}
            if url.endswith("/parent")
            else {"files": []}
        )
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    def post(url, **kwargs):
        created.append(kwargs["json"])
        return httpx.Response(200, json={"id": "new-folder"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    assert ensure_folder({}, "parent", "workspace-id", "Register name") == "new-folder"
    assert created == [
        {
            "name": "Register name",
            "mimeType": "application/vnd.google-apps.folder",
            "parents": ["parent"],
            "appProperties": {"policyatlas_register_folder": "workspace-id"},
        }
    ]
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            200, json={"trashed": True}, request=httpx.Request("GET", url)
        ),
    )
    with pytest.raises(ValueError, match="unavailable"):
        ensure_folder({}, "parent", "workspace-id", "Register name")


def test_restore_rejects_schema_mismatch_bad_zip_and_upload_limits(client, monkeypatch):
    content = client.get(BASE + "/download").content
    different_schema = change_archive(
        content, manifest_change=lambda manifest, files: manifest.update(migration_heads=["future"])
    )
    assert archive_upload(client, different_schema).status_code == 422
    assert archive_upload(client, different_schema, restore=True).status_code == 409
    assert archive_upload(client, b"not-a-zip").status_code == 422
    monkeypatch.setattr("app.policy_register_backup.MAX_ZIP_BYTES", 5)
    assert archive_upload(client, content).status_code == 413


@pytest.mark.parametrize("restart", [False, True])
def test_pre_uppercase_zip_restores_head_and_shared_fc_codes(client, accounts, postgres_engine, restart):
    seed_family(client, postgres_engine, accounts("alice"))
    content = client.get(BASE + "/download", headers=accounts("alice")).content

    def lowercase_metadata(rows):
        index = rows[0].index("fc_code")
        for row in rows[1:]:
            row[index] = row[index].lower()

    def lowercase_heads(rows):
        code_index, hash_index = rows[0].index("f_code"), rows[0].index("f_code_key")
        for row in rows[1:]:
            row[code_index] = row[code_index].lower()
            row[hash_index] = hashlib.sha256(row[code_index].encode()).hexdigest()

    older = change_archive(content, table="policy_metadata", mutate=lowercase_metadata)
    older = change_archive(older, table="families", mutate=lowercase_heads)
    older = change_archive(older, manifest_change=lambda manifest, files: manifest.update(migration_heads=["0011"]))
    preview = archive_upload(client, older, accounts("bob"))
    assert preview.status_code == 200, preview.text
    restored = archive_upload(client, older, accounts("bob"), restore=True, sha=preview.json()["sha256"], restart=restart)
    assert restored.status_code == 200, restored.text
    _, original = read_policy_register(content)
    code = "FC00001" if restart else "FC00042"
    if restart:
        for row in original["policy_metadata"]:
            row["fc_code"] = code
        original["families"][0].update(f_code=code, f_code_key=hashlib.sha256(code.encode()).hexdigest())
    _, recovered = read_policy_register(client.get(BASE + "/download", headers=accounts("bob")).content)
    assert recovered == original
    assert {row["fc_code"] for row in recovered["policy_metadata"]} == {code}
    assert recovered["families"][0]["f_code"] == code


def test_singleton_backup_recomputes_automatic_head_without_a_saved_head_row(client, accounts):
    assert client.post("/api/v1/policies", headers=accounts("alice"), json={
        "policy_number": "ONLY", "policy_holder": "Automatic head", "mobile": "000123", "address": "Head address",
    }).status_code == 201
    content = client.get(BASE + "/download", headers=accounts("alice")).content
    manifest, records = read_policy_register(content)
    assert manifest["tables"]["families"]["rows"] == 0 and records["families"] == []
    assert archive_upload(client, content, accounts("bob"), restore=True).status_code == 200
    family = client.get("/api/v1/families", headers=accounts("bob")).json()["items"][0]
    assert family["fc_code"] == "FC00001"
    assert family["family_head"] == {"policy_number": "ONLY", "name": "Automatic head", "mobile": "000123",
                                     "address": "Head address", "automatic": True, "revision": None}


def test_daily_run_lock_prevents_overlapping_jobs(client, postgres_engine):
    client.get("/api/v1/workspaces")
    from sqlalchemy import text

    with postgres_engine.connect() as connection:
        connection.execute(
            text("SELECT pg_advisory_lock(hashtext('policyatlas:daily-register-backup'))")
        )
        try:
            with pytest.raises(ValueError, match="already running"):
                run_daily_backups(postgres_engine, {}, "root")
        finally:
            connection.execute(
                text("SELECT pg_advisory_unlock(hashtext('policyatlas:daily-register-backup'))")
            )


@pytest.mark.parametrize('cadence', ['weekly', 'monthly'])
def test_periodic_backups_export_every_workspace_in_separate_folders(client, postgres_engine, accounts, monkeypatch, cadence):
    alice = seed_family(client, postgres_engine, accounts('alice'))
    bob = workspace(client, accounts, 'bob')
    uploads, pruned = [], []
    monkeypatch.setattr('app.daily_register_backup.google_access_token', lambda token: 'test')
    monkeypatch.setattr('app.daily_register_backup.ensure_folder', lambda headers, parent, identity, name: identity)

    def upload(path, token, folder, **kwargs):
        manifest, records = read_policy_register(path.read_bytes())
        identity = manifest['workspace']['id']
        assert folder == f'{identity}-{cadence}'
        assert kwargs['properties']['cadence'] == cadence
        uploads.append((identity, len(records['policies'])))
        return {'id': f'verified-{identity}'}

    monkeypatch.setattr('app.daily_register_backup.upload_backup_file', upload)
    monkeypatch.setattr('app.daily_register_backup.prune_daily_backups', lambda *args, **kwargs: pruned.append((args, kwargs)))
    assert run_daily_backups(postgres_engine, {}, 'root', cadence=cadence) == 0
    assert set(uploads) == {(alice, 3), (bob, 0)}
    assert len(pruned) == 2
    assert all(kwargs == {'cadence': cadence} for _, kwargs in pruned)
