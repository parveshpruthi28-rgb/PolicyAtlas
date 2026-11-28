import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError

from app.models import DEFAULT_WORKSPACE_ID, Policy, PolicyMetadata, Workspace
from app.register_backup import export_register, restore_register
from app.schemas import POLICY_FIELDS
from tests.commission_factory import commission_row
from tests.pdf_factory import example
from tests.test_api import upload
from tests.test_commission_api import apply, commission_upload, commit, preview
from tests.test_workspaces import accounts as accounts

pytestmark = pytest.mark.integration


def create(client, number, **values):
    response = client.post("/api/v1/policies", json={"policy_number": number, **values})
    assert response.status_code == 201, response.text
    return response.json()


def test_fc_codes_are_separate_from_family_codes_and_are_searchable(client):
    first = create(client, "BLANK")
    second = create(client, "SUPPLIED", f_code="f000301")
    third = create(client, "RELATIVE", f_code="f000301")
    assert [p["fc_code"] for p in [first, second, third]] == ["FC00001", "FC00002", "FC00003"]
    assert first["values"]["f_code"] == ""
    assert second["values"]["f_code"] == third["values"]["f_code"] == "f000301"
    groups = client.get("/api/v1/families").json()["items"]
    assert sorted(group["policy_count"] for group in groups) == [1, 1, 1]
    result = client.get("/api/v1/policies?search=FC00002").json()
    assert result["total"] == 1 and result["items"][0]["values"]["policy_number"] == "SUPPLIED"


def test_updates_archive_restore_and_import_retries_keep_fc_code(client):
    file = upload(client, [example(f_code="")])
    result = commit(client, file)
    assert result.status_code == 200, result.text
    assert commit(client, file).json() == result.json()
    assert create(client, "NEXT")["fc_code"] == "FC00002"
    policy = client.get("/api/v1/policies/000000001").json()
    assert policy["fc_code"] == "FC00001" and policy["values"]["f_code"] == ""
    assert client.patch("/api/v1/policies/000000001", json={"expected_version": 1, "values": {"f_code": "FAMILY"}}).status_code == 200
    commission = commission_upload(client)
    row = preview(client, commission)["rows"][0]
    assert commit(client, commission, [apply(row)]).status_code == 200
    updated = client.get("/api/v1/policies/000000001").json()
    assert updated["fc_code"] == "FC00001" and updated["values"]["f_code"] == "FAMILY"
    version = updated["metadata"]["version"]
    assert client.delete(f"/api/v1/policies/000000001?expected_version={version}").status_code == 200
    restored = client.post("/api/v1/policies/000000001/restore", json={"expected_version": version + 1})
    assert restored.status_code == 200 and restored.json()["fc_code"] == "FC00001"


def test_fc_codes_cannot_be_supplied_or_edited_by_api_or_database(client, postgres_engine):
    assert client.post("/api/v1/policies", json={"policy_number": "BAD", "fc_code": "FC00900"}).status_code == 422
    assert create(client, "A")["fc_code"] == "FC00001"
    assert client.patch("/api/v1/policies/A", json={"expected_version": 1, "values": {"fc_code": "FC00999"}}).status_code == 422
    # Trusted database recovery may assign shared family codes. Normal policy
    # editing cannot: only the dedicated, versioned transfer API can move them.
    with postgres_engine.begin() as connection:
        connection.execute(text("UPDATE policy_metadata SET fc_code = 'FC00999' WHERE policy_number = 'A'"))
    assert client.get("/api/v1/policies/A").json()["fc_code"] == "FC00999"
    # A failed database insert rolls back both its policy and counter changes.
    with pytest.raises(DBAPIError), postgres_engine.begin() as connection:
        connection.execute(insert(PolicyMetadata), {"policy_number": "A"})
    with postgres_engine.begin() as connection:
        connection.execute(insert(Policy), {"policy_number": "DUPLICATE"})
        connection.execute(insert(PolicyMetadata), {"policy_number": "DUPLICATE", "fc_code": "FC00001"})
    assert create(client, "AFTER")["fc_code"] == "FC01000"


def test_codes_restart_after_full_deletion_and_grow_beyond_five_digits(client, postgres_engine):
    assert create(client, "FIRST")["fc_code"] == "FC00001"
    removed = client.request("DELETE", "/api/v1/maintenance/policies", json={"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 1})
    assert removed.status_code == 200, removed.text
    assert create(client, "SECOND")["fc_code"] == "FC00001"
    with postgres_engine.begin() as connection:
        connection.execute(text("UPDATE workspaces SET last_fc_number = 99998 WHERE id = :id"), {"id": DEFAULT_WORKSPACE_ID})
    assert create(client, "END")["fc_code"] == "FC99999"
    assert create(client, "NEXT")["fc_code"] == "FC100000"


def test_failed_and_skipped_import_rows_do_not_allocate_codes(client):
    assert create(client, "000000001")["fc_code"] == "FC00001"
    file = upload(client, [example("000000002", f_code=""), example("000000001", f_code="F1")])
    assert commit(client, file).status_code == 409
    rows = preview(client, file)["rows"]
    injected = commit(client, file, [{"row_id": rows[0]["row_id"], "action": "apply", "overrides": {"fc_code": "FC00999"}}])
    assert injected.status_code == 422
    result = commit(client, file, [{"row_id": row["row_id"], "action": "skip"} for row in rows])
    assert result.status_code == 200 and result.json()["skipped"] == 2
    assert create(client, "AFTER")["fc_code"] == "FC00002"


def test_concurrent_creates_and_imports_get_unique_fc_codes(client):
    nb = upload(client, [example("000000001", f_code=""), example("000000002", f_code="F001")])
    commission = commission_upload(client, [commission_row("000000003"), commission_row("000000004")])
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(create, client, f"MANUAL{i}") for i in range(3)]
        futures += [executor.submit(commit, client, file) for file in [nb, commission]]
        results = [future.result(timeout=30) for future in futures]
    assert all(result.status_code == 200 for result in results[3:])
    codes = [policy["fc_code"] for policy in client.get("/api/v1/policies").json()["items"]]
    assert len(codes) == len(set(codes)) == 7
    assert set(codes) == {f"FC{number:05d}" for number in range(1, 8)}


def test_workspace_counters_are_independent(client, accounts):
    for actor in ["alice", "bob"]:
        for number, expected in [("SAME", "FC00001"), ("SECOND", "FC00002")]:
            result = client.post("/api/v1/policies", headers=accounts(actor), json={"policy_number": number})
            assert result.status_code == 201 and result.json()["fc_code"] == expected


def test_csv_restore_into_new_workspace_preserves_fc_codes_and_advances_counter(client, postgres_engine, tmp_path):
    create(client, "ORIGINAL")
    archive = tmp_path / "register.zip"
    export_register(postgres_engine, archive)
    target = str(uuid.uuid4())
    with postgres_engine.begin() as connection:
        connection.execute(insert(Workspace), {"id": target, "name": "Recovery workspace"})
    restore_register(postgres_engine, archive, "RESTORE_EMPTY_REGISTER", workspace_id=target)
    with postgres_engine.begin() as connection:
        connection.execute(insert(Policy), {"workspace_id": target, "policy_number": "NEW"})
        connection.execute(insert(PolicyMetadata), {"workspace_id": target, "policy_number": "NEW"})
        codes = connection.execute(select(PolicyMetadata.policy_number, PolicyMetadata.fc_code).where(PolicyMetadata.workspace_id == target)).all()
        assert dict(codes) == {"ORIGINAL": "FC00001", "NEW": "FC00002"}


def test_migration_backfills_active_and_archived_policies_without_changing_values(postgres_engine):
    schema = "fc_" + uuid.uuid4().hex
    with postgres_engine.begin() as connection:
        original = connection.scalar(text("SHOW search_path"))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "0006")
        for number, timestamp, deleted in [("Z", "2020-01-01", True), ("A", "2021-01-01", False)]:
            values = dict.fromkeys(POLICY_FIELDS, "")
            values.update(policy_number=number, f_code="F007", mobile="000123")
            connection.execute(text(f"INSERT INTO policies ({', '.join(POLICY_FIELDS)}) VALUES ({', '.join(':' + field for field in POLICY_FIELDS)})"), values)
            connection.execute(text("INSERT INTO policy_metadata (policy_number, created_at, updated_at, version, deleted_at, manual_status) VALUES (:number, :stamp, :stamp, 7, :deleted, 'surrender')"),
                               {"number": number, "stamp": timestamp, "deleted": timestamp if deleted else None})
        before = connection.execute(text("SELECT * FROM policy_metadata ORDER BY policy_number")).mappings().all()
        command.upgrade(config, "0008")
        after = connection.execute(text("SELECT * FROM policy_metadata ORDER BY policy_number")).mappings().all()
        assert [row["fc_code"] for row in after] == ["fc002", "fc001"]
        assert [{key: value for key, value in row.items() if key != "fc_code"} for row in after] == before
        assert connection.scalar(text("SELECT last_fc_number FROM workspaces")) == 2
        assert connection.execute(text("SELECT f_code, mobile FROM policies ORDER BY policy_number")).all() == [("F007", "000123"), ("F007", "000123")]
        command.downgrade(config, "0006")
        command.upgrade(config, "0008")
        assert connection.scalar(text("SELECT count(*) FROM policy_metadata WHERE fc_code IS NOT NULL")) == 2
        connection.execute(text("SELECT set_config('search_path', :original, true)"), {"original": original})
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
