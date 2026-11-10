"""Shared FC families are controlled by reviewed manual assignments, never PDFs."""
import io
import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import pdfplumber
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select, text

from app.models import Policy, PolicyMetadata, Workspace
from app.register_backup import export_register, restore_register
from tests.test_fc_codes import create as create_policy
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/fc-code-transfers"


def create(client, number, **values):
    create_policy(client, number, **values)
    return client.get(f"/api/v1/policies/{number}").json()


def snapshot(policy):
    return {"policy_number": policy["values"]["policy_number"],
            "expected_version": policy["metadata"]["version"], "expected_fc_code": policy["fc_code"]}


def move(client, policies, code, destination=None, **kwargs):
    return client.post(ENDPOINT, json={"destination_fc_code": code, "policies": [snapshot(p) for p in policies],
                                      **({"destination_policy": snapshot(destination)} if destination else {})}, **kwargs)


def test_manual_transfer_groups_selected_policies_and_preserves_source_values(client):
    first = create(client, "A", f_code="Imported-A", total_premium="10")
    second = create(client, "B", f_code="Imported-B", total_premium="20")
    untouched = create(client, "C", f_code="Imported-A")
    assert client.get("/api/v1/families").json()["total"] == 3
    result = move(client, [second], first["fc_code"], first)
    assert result.status_code == 200, result.text
    assert result.json() == {"destination_fc_code": "fc001", "updated": 1, "unchanged": 0,
                             "policies": [{"policy_number": "B", "from_fc_code": "fc002", "to_fc_code": "fc001", "version": 2}]}
    saved = client.get("/api/v1/policies/B").json()
    assert saved["values"] == second["values"]
    assert saved["metadata"]["last_import_id"] == second["metadata"]["last_import_id"]
    assert client.get("/api/v1/policies/C").json() == untouched
    family = client.get("/api/v1/families?search=fc001").json()["items"][0]
    assert {p["values"]["policy_number"] for p in family["policies"]} == {"A", "B"}
    assert family["total_premium"] == "30.00"
    history = client.get("/api/v1/policies/B/history").json()["items"][0]
    assert history["action"] == "fc_code_transfer"
    assert history["before"]["fc_code"] == "fc002" and history["after"]["fc_code"] == "fc001"
    assert move(client, [saved], "fc001").json()["unchanged"] == 1


def test_manual_new_family_advances_sequence_and_new_policy_can_join_existing_family(client):
    first = create(client, "A")
    assert move(client, [first], "fc900").status_code == 200
    joined = create(client, "B", fc_code="fc900")
    assert joined["fc_code"] == "fc900"
    assert create(client, "C")["fc_code"] == "fc901"
    assert client.post("/api/v1/policies", json={"policy_number": "BAD", "fc_code": "fc888"}).status_code == 422
    assert create(client, "D")["fc_code"] == "fc902"
    assert client.get("/api/v1/family-members?fc_code=fc900").json()["total"] == 1  # identical blank members dedupe
    # Original source-field edits cannot change FC grouping.
    assert client.patch("/api/v1/policies/B", json={"expected_version": 1, "values": {"f_code": "fc902"}}).json()["fc_code"] == "fc900"


@pytest.mark.parametrize("code", ["", " ", "F001", "fc000", "fc9223372036854775808", "fc1", "fc001 "])
def test_invalid_destinations_do_not_change_any_policy(client, code):
    first = create(client, "A")
    assert move(client, [first], code).status_code == 422
    assert client.get("/api/v1/policies/A").json() == first


def test_stale_source_or_destination_and_duplicates_roll_back_whole_transfer(client):
    first, second, target = [create(client, n) for n in ["A", "B", "TARGET"]]
    assert client.patch("/api/v1/policies/B", json={"expected_version": 1, "values": {"mobile": "123"}}).status_code == 200
    assert move(client, [first, second], "fc003", target).status_code == 409
    assert client.get("/api/v1/policies/A").json() == first
    assert move(client, [first, first], "fc003", target).status_code == 422
    assert move(client, [target], "fc999").status_code == 200
    assert move(client, [first], "fc003", target).status_code == 409
    assert client.get("/api/v1/policies/A").json() == first
    assert client.delete("/api/v1/policies/A?expected_version=1").status_code == 200
    assert move(client, [first], "fc004").status_code == 409


def test_concurrent_transfers_accept_only_one_source_snapshot(client):
    first = create(client, "A")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda code: move(client, [first], code), ["fc800", "fc900"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert client.get("/api/v1/policies/A").json()["metadata"]["version"] == 2


def test_transfers_and_candidates_are_private(client, accounts):
    headers = {actor: accounts(actor) for actor in ["alice", "bob"]}
    policies = {}
    for actor in headers:
        workspace(client, accounts, actor)
        result = client.post("/api/v1/policies", headers=headers[actor], json={"policy_number": actor})
        assert result.status_code == 201
        policies[actor] = result.json()
    assert move(client, [policies["alice"]], "fc900", headers=headers["bob"]).status_code == 404
    assert move(client, [policies["alice"]], "fc900", headers={"Authorization": ""}).status_code == 401
    result = client.get(ENDPOINT + "/candidates?fc_code=fc001", headers=headers["alice"]).json()
    assert [p["values"]["policy_number"] for p in result["items"]] == ["alice"]
    assert move(client, [policies["alice"]], "fc900", headers=headers["alice"]).status_code == 200
    assert client.get("/api/v1/policies/bob", headers=headers["bob"]).json()["fc_code"] == "fc001"


def test_shared_fc_codes_survive_register_backup_restore(client, postgres_engine, tmp_path):
    first, second = create(client, "A"), create(client, "B")
    assert move(client, [second], first["fc_code"]).status_code == 200
    archive = tmp_path / "families.zip"
    export_register(postgres_engine, archive)
    target = str(uuid.uuid4())
    with postgres_engine.begin() as connection:
        connection.execute(insert(Workspace), {"id": target, "name": "Restored family"})
    restore_register(postgres_engine, archive, "RESTORE_EMPTY_REGISTER", workspace_id=target)
    with postgres_engine.begin() as connection:
        connection.execute(insert(Policy), {"workspace_id": target, "policy_number": "NEW"})
        connection.execute(insert(PolicyMetadata), {"workspace_id": target, "policy_number": "NEW"})
        codes = dict(connection.execute(select(PolicyMetadata.policy_number, PolicyMetadata.fc_code).where(PolicyMetadata.workspace_id == target)).all())
    assert codes == {"A": "fc001", "B": "fc001", "NEW": "fc002"}


def test_migration_preserves_existing_families_heads_sources_and_counters(postgres_engine):
    schema = "fc_family_" + uuid.uuid4().hex
    with postgres_engine.begin() as connection:
        original = connection.scalar(text("SHOW search_path"))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "0008")
        for number, code in [("A", "F1"), ("B", "F1"), ("C", ""), ("D", " \t"), ("E", "fc001"), ("F", "F1 "), ("G", "f1")]:
            connection.execute(insert(Policy), {"policy_number": number, "f_code": code, "mobile": "00123"})
            connection.execute(insert(PolicyMetadata), {"policy_number": number, "version": 7})
        connection.execute(text("INSERT INTO family_heads (f_code_key, f_code, policy_number, revision, chosen_at, chosen_by) VALUES (encode(sha256(convert_to('F1', 'UTF8')), 'hex'), 'F1', 'B', 'head-revision', CURRENT_TIMESTAMP, 'tester'), (encode(sha256(convert_to('fc001', 'UTF8')), 'hex'), 'fc001', 'E', 'second-head', CURRENT_TIMESTAMP, 'tester')"))
        connection.execute(text("UPDATE policy_metadata SET deleted_at = CURRENT_TIMESTAMP WHERE policy_number = 'A'"))
        before = connection.execute(text("SELECT * FROM policies ORDER BY policy_number")).all()
        command.upgrade(config, "head")
        assert dict(connection.execute(text("SELECT policy_number, fc_code FROM policy_metadata")).all()) == {"A": "fc001", "B": "fc001", "C": "fc003", "D": "fc004", "E": "fc005", "F": "fc006", "G": "fc007"}
        assert connection.scalar(text("SELECT last_fc_number FROM workspaces")) == 7
        assert connection.execute(text("SELECT * FROM policies ORDER BY policy_number")).all() == before
        assert connection.execute(text("SELECT DISTINCT version FROM policy_metadata")).scalars().all() == [7]
        assert connection.execute(text("SELECT f_code, revision FROM family_heads ORDER BY f_code")).all() == [("fc001", "head-revision"), ("fc005", "second-head")]
        assert connection.scalar(text("SELECT f_code_key = encode(sha256(convert_to('fc001', 'UTF8')), 'hex') FROM family_heads WHERE policy_number = 'B'"))
        connection.execute(insert(Policy), {"policy_number": "NEXT"})
        connection.execute(insert(PolicyMetadata), {"policy_number": "NEXT"})
        assert connection.scalar(text("SELECT fc_code FROM policy_metadata WHERE policy_number = 'NEXT'")) == "fc008"
        connection.execute(text("SELECT set_config('search_path', :original, true)"), {"original": original})
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


@pytest.mark.parametrize("view", ["policy", "family"])
def test_due_pdf_and_search_use_fc_code_after_transfer(client, view):
    first = create(client, "DUE-A", f_code="SOURCE-A", fup_date="10/11/2026", total_premium="10")
    second = create(client, "DUE-B", f_code="SOURCE-B", fup_date="11/11/2026", total_premium="20")
    assert move(client, [second], first["fc_code"]).status_code == 200
    params = {"date_from": "2026-11-01", "date_to": "2026-11-30", "search": "FC001"}
    assert client.get("/api/v1/due-list", params=params).json()["total"] == 2
    result = client.get("/api/v1/due-list/download", params={**params, "view": view, "columns": "policy_number,fc_code,total_premium"})
    assert result.status_code == 200, result.text
    with pdfplumber.open(io.BytesIO(result.content)) as pdf:
        content = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "FC Code" in content and "fc001" in content
    assert "DUE-A" in content and "DUE-B" in content
    assert "SOURCE-A" not in content and "SOURCE-B" not in content
    if view == "family":
        assert "Total families: 1" in content and "30.00" in content


@pytest.mark.parametrize("old_head", ["0007", "0008"])
def test_older_register_restore_converts_imported_families(client, postgres_engine, tmp_path, old_head):
    from tests.test_register_backup import rewrite_archive

    create(client, "A", f_code="FAMILY")
    create(client, "B", f_code="FAMILY")
    archive = tmp_path / "before-fc-families.zip"
    export_register(postgres_engine, archive)

    def older_manifest(files):
        manifest = json.loads(files["manifest.json"])
        manifest["migration_heads"] = [old_head]
        files["manifest.json"] = json.dumps(manifest).encode()

    rewrite_archive(archive, older_manifest)
    target = str(uuid.uuid4())
    with postgres_engine.begin() as connection:
        connection.execute(insert(Workspace), {"id": target, "name": "Recovered older family"})
    restore_register(postgres_engine, archive, "RESTORE_EMPTY_REGISTER", workspace_id=target)
    with postgres_engine.begin() as connection:
        codes = connection.execute(select(PolicyMetadata.fc_code).where(PolicyMetadata.workspace_id == target)).scalars().all()
        assert codes == ["fc001", "fc001"]
        connection.execute(insert(Policy), {"workspace_id": target, "policy_number": "NEXT"})
        connection.execute(insert(PolicyMetadata), {"workspace_id": target, "policy_number": "NEXT"})
        assert connection.scalar(select(PolicyMetadata.fc_code).where(PolicyMetadata.workspace_id == target, PolicyMetadata.policy_number == "NEXT")) == "fc003"
