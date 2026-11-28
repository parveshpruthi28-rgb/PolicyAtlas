"""Shared FC families are controlled by reviewed manual assignments, never PDFs."""
import io
import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import pdfplumber
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event, insert, select, text

from app.models import FamilyHead, Policy, PolicyMetadata, Workspace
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
    assert result.json() == {"destination_fc_code": "FC00001", "updated": 1, "unchanged": 0,
                             "policies": [{"policy_number": "B", "from_fc_code": "FC00002", "to_fc_code": "FC00001", "version": 2}]}
    saved = client.get("/api/v1/policies/B").json()
    assert saved["values"] == second["values"]
    assert saved["metadata"]["last_import_id"] == second["metadata"]["last_import_id"]
    assert client.get("/api/v1/policies/C").json() == untouched
    family = client.get("/api/v1/families?search=FC00001").json()["items"][0]
    assert {p["values"]["policy_number"] for p in family["policies"]} == {"A", "B"}
    assert family["total_premium"] == "30.00"
    history = client.get("/api/v1/policies/B/history").json()["items"][0]
    assert history["action"] == "fc_code_transfer"
    assert history["before"]["fc_code"] == "FC00002" and history["after"]["fc_code"] == "FC00001"
    assert move(client, [saved], "FC00001").json()["unchanged"] == 1


def test_manual_new_family_advances_sequence_and_new_policy_can_join_existing_family(client):
    first = create(client, "A")
    assert move(client, [first], "FC00900").status_code == 200
    joined = create(client, "B", fc_code="FC00900")
    assert joined["fc_code"] == "FC00900"
    assert create(client, "C")["fc_code"] == "FC00901"
    assert client.post("/api/v1/policies", json={"policy_number": "BAD", "fc_code": "FC00888"}).status_code == 422
    assert create(client, "D")["fc_code"] == "FC00902"
    assert client.get("/api/v1/family-members?fc_code=FC00900").json()["total"] == 1  # identical blank members dedupe
    # Original source-field edits cannot change FC grouping.
    assert client.patch("/api/v1/policies/B", json={"expected_version": 1, "values": {"f_code": "FC00902"}}).json()["fc_code"] == "FC00900"


def test_selected_destination_remains_head_after_members_join(client):
    first, second = create(client, "FIRST"), create(client, "SECOND")
    destination = create(client, "DESTINATION", policy_holder="Family Head", mobile="000123", address="Head address")
    before = client.get('/api/v1/policies').json()['items']
    assert next(p for p in before if p['values']['policy_number'] == 'DESTINATION')['family_head']['automatic'] is True
    result = move(client, [first, second], destination['fc_code'], destination)
    assert result.status_code == 200, result.text
    family = client.get('/api/v1/families', params={'search': destination['fc_code']}).json()['items'][0]
    assert family['family_head']['policy_number'] == 'DESTINATION'
    assert family['family_head']['automatic'] is False
    assert family['family_head']['mobile'] == '000123' and family['family_head']['address'] == 'Head address'
    roles = {p['values']['policy_number']: p['family_role'] for p in client.get('/api/v1/policies').json()['items']}
    assert roles == {'FIRST': 'member', 'SECOND': 'member', 'DESTINATION': 'head'}
    assert client.get('/api/v1/policies/DESTINATION').json() == destination
    history = client.get('/api/v1/policies/DESTINATION/history').json()['items']
    choices = [change for change in history if change['action'] == 'choose_family_head']
    assert len(choices) == 1 and choices[0]['after']['family_head_policy_number'] == 'DESTINATION'
    third = create(client, 'THIRD')
    assert move(client, [third], destination['fc_code'], destination).status_code == 200
    after = client.get('/api/v1/families', params={'search': destination['fc_code']}).json()['items'][0]
    assert after['family_head'] == family['family_head']
    assert len(client.get('/api/v1/policies/DESTINATION/history').json()['items']) == len(history)


@pytest.mark.parametrize('saved_head', [False, True])
def test_transfer_respects_saved_head_or_chooses_selected_member_when_no_head_exists(client, saved_head):
    head = create(client, 'HEAD')
    destination = create(client, 'MEMBER', fc_code=head['fc_code'])
    source = create(client, 'SOURCE')
    previous = None
    if saved_head:
        selected = client.post('/api/v1/family-heads', json={
            'policy_number': 'HEAD', 'expected_version': 1,
            'expected_fc_code': head['fc_code'], 'expected_head_revision': None,
        })
        assert selected.status_code == 200
        previous = selected.json()['revision']
    result = move(client, [source], head['fc_code'], destination)
    assert result.status_code == 200, result.text
    family = client.get('/api/v1/families', params={'search': head['fc_code']}).json()['items'][0]
    assert family['family_head']['policy_number'] == ('HEAD' if saved_head else 'MEMBER')
    if saved_head:
        assert family['family_head']['revision'] == previous


def test_destination_selected_as_a_source_keeps_head_and_counts_as_unchanged(client):
    source, destination = create(client, 'SOURCE'), create(client, 'DESTINATION')
    result = move(client, [source, destination], destination['fc_code'], destination)
    assert result.status_code == 200, result.text
    assert result.json()['updated'] == 1 and result.json()['unchanged'] == 1
    family = client.get('/api/v1/families', params={'search': destination['fc_code']}).json()['items'][0]
    assert family['family_head']['policy_number'] == 'DESTINATION'


def test_transfer_failure_rolls_back_the_destination_head_choice(client, postgres_engine):
    source, destination = create(client, 'SOURCE'), create(client, 'DESTINATION')
    history = client.get('/api/v1/policies/DESTINATION/history').json()

    def fail(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith('INSERT INTO policy_changes'):
            raise RuntimeError('Injected transfer history failure')

    event.listen(postgres_engine, 'before_cursor_execute', fail)
    try:
        assert move(client, [source], destination['fc_code'], destination).status_code == 500
    finally:
        event.remove(postgres_engine, 'before_cursor_execute', fail)
    with postgres_engine.connect() as connection:
        assert connection.execute(select(FamilyHead)).all() == []
    assert client.get('/api/v1/policies/SOURCE').json() == source
    assert client.get('/api/v1/policies/DESTINATION/history').json() == history


def test_concurrent_transfers_to_same_destination_save_one_head_choice(client):
    first, second, destination = [create(client, n) for n in ['FIRST', 'SECOND', 'DESTINATION']]
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda policy: move(client, [policy], destination['fc_code'], destination), [first, second]))
    assert [response.status_code for response in responses] == [200, 200]
    family = client.get('/api/v1/families', params={'search': destination['fc_code']}).json()['items'][0]
    assert family['family_head']['policy_number'] == 'DESTINATION'
    history = client.get('/api/v1/policies/DESTINATION/history').json()['items']
    assert len([change for change in history if change['action'] == 'choose_family_head']) == 1


@pytest.mark.parametrize("code", ["", " ", "F001", "FC000", "FC9223372036854775808", "FC1", "FC00001 "])
def test_invalid_destinations_do_not_change_any_policy(client, code):
    first = create(client, "A")
    assert move(client, [first], code).status_code == 422
    assert client.get("/api/v1/policies/A").json() == first


def test_stale_source_or_destination_and_duplicates_roll_back_whole_transfer(client):
    first, second, target = [create(client, n) for n in ["A", "B", "TARGET"]]
    assert client.patch("/api/v1/policies/B", json={"expected_version": 1, "values": {"mobile": "123"}}).status_code == 200
    assert move(client, [first, second], "FC00003", target).status_code == 409
    assert client.get("/api/v1/policies/A").json() == first
    assert move(client, [first, first], "FC00003", target).status_code == 422
    assert move(client, [target], "FC00999").status_code == 200
    assert move(client, [first], "FC00003", target).status_code == 409
    assert client.get("/api/v1/policies/A").json() == first
    assert client.delete("/api/v1/policies/A?expected_version=1").status_code == 200
    assert move(client, [first], "FC00004").status_code == 409


def test_concurrent_transfers_accept_only_one_source_snapshot(client):
    first = create(client, "A")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda code: move(client, [first], code), ["FC00800", "FC00900"]))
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
    assert move(client, [policies["alice"]], "FC00900", headers=headers["bob"]).status_code == 404
    assert move(client, [policies["alice"]], "FC00900", headers={"Authorization": ""}).status_code == 401
    result = client.get(ENDPOINT + "/candidates?search=fc00001", headers=headers["alice"]).json()
    assert [p["values"]["policy_number"] for p in result["items"]] == ["alice"]
    assert move(client, [policies["alice"]], "FC00900", headers=headers["alice"]).status_code == 200
    assert client.get("/api/v1/policies/bob", headers=headers["bob"]).json()["fc_code"] == "FC00001"


def test_candidate_search_matches_names_numbers_and_fc_codes(client):
    create(client, "000123", policy_holder="Asha One")
    create(client, "000456", policy_holder="Ravi Two")
    create(client, "000789", policy_holder="FC00001 Relative")
    create(client, "ARCHIVED", policy_holder="Asha Archived")
    assert client.delete("/api/v1/policies/ARCHIVED?expected_version=1").status_code == 200

    def results(search, **params):
        response = client.get(ENDPOINT + "/candidates", params={"search": search, **params})
        assert response.status_code == 200, response.text
        body = response.json()
        return body["total"], [p["values"]["policy_number"] for p in body["items"]]

    assert results("  aSh  ") == (1, ["000123"])
    assert results("045") == (1, ["000456"])
    # One query can match a code on one policy and a name on another.
    assert results("fc00001") == (2, ["000123", "000789"])
    assert results("fc00", limit=1, offset=1) == (3, ["000789"])
    assert results("fc00", fc_code="FC00002") == (1, ["000456"])
    assert results("%") == (0, [])
    assert results("_") == (0, [])
    assert results("no matches") == (0, [])
    assert results("  ")[0] == 3


@pytest.mark.parametrize('search', ['9876543210', '(98765)-43210', '  76543  ', '+91 (98765) 43210'])
def test_candidate_search_matches_partial_and_formatted_phone_numbers(client, search):
    create(client, 'PHONE', mobile='+91 (98765)-43210')
    create(client, 'OTHER', mobile='000001')
    create(client, 'ARCHIVED', mobile='9876543210')
    assert client.delete('/api/v1/policies/ARCHIVED?expected_version=1').status_code == 200
    response = client.get(ENDPOINT + '/candidates', params={'search': search})
    assert response.status_code == 200, response.text
    assert response.json()['total'] == 1
    assert [p['values']['policy_number'] for p in response.json()['items']] == ['PHONE']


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
    assert codes == {"A": "FC00001", "B": "FC00001", "NEW": "FC00002"}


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
        assert dict(connection.execute(text("SELECT policy_number, fc_code FROM policy_metadata")).all()) == {"A": "FC001", "B": "FC001", "C": "FC003", "D": "FC004", "E": "FC005", "F": "FC006", "G": "FC007"}
        assert connection.scalar(text("SELECT last_fc_number FROM workspaces")) == 7
        assert connection.execute(text("SELECT * FROM policies ORDER BY policy_number")).all() == before
        assert connection.execute(text("SELECT DISTINCT version FROM policy_metadata")).scalars().all() == [7]
        assert connection.execute(text("SELECT f_code, revision FROM family_heads ORDER BY f_code")).all() == [("FC001", "head-revision"), ("FC005", "second-head")]
        assert connection.scalar(text("SELECT f_code_key = encode(sha256(convert_to('FC001', 'UTF8')), 'hex') FROM family_heads WHERE policy_number = 'B'"))
        connection.execute(insert(Policy), {"policy_number": "NEXT"})
        connection.execute(insert(PolicyMetadata), {"policy_number": "NEXT"})
        assert connection.scalar(text("SELECT fc_code FROM policy_metadata WHERE policy_number = 'NEXT'")) == "FC00008"
        connection.execute(text("SELECT set_config('search_path', :original, true)"), {"original": original})
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


@pytest.mark.parametrize("view", ["policy", "family"])
def test_due_pdf_and_search_use_fc_code_after_transfer(client, view):
    first = create(client, "DUE-A", f_code="SOURCE-A", fup_date="10/11/2026", total_premium="10")
    second = create(client, "DUE-B", f_code="SOURCE-B", fup_date="11/11/2026", total_premium="20")
    assert move(client, [second], first["fc_code"]).status_code == 200
    params = {"date_from": "2026-11-01", "date_to": "2026-11-30", "search": "FC00001"}
    assert client.get("/api/v1/due-list", params=params).json()["total"] == 2
    result = client.get("/api/v1/due-list/download", params={**params, "view": view, "columns": "policy_number,fc_code,total_premium"})
    assert result.status_code == 200, result.text
    with pdfplumber.open(io.BytesIO(result.content)) as pdf:
        content = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "FC Code" in content and "FC00001" in content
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
        assert codes == ["FC00001", "FC00001"]
        connection.execute(insert(Policy), {"workspace_id": target, "policy_number": "NEXT"})
        connection.execute(insert(PolicyMetadata), {"workspace_id": target, "policy_number": "NEXT"})
        assert connection.scalar(select(PolicyMetadata.fc_code).where(PolicyMetadata.workspace_id == target, PolicyMetadata.policy_number == "NEXT")) == "FC00003"


def test_uppercase_migration_preserves_heads_contacts_versions_and_next_code(postgres_engine):
    import hashlib

    schema = "uppercase_fc_" + uuid.uuid4().hex
    with postgres_engine.begin() as connection:
        original = connection.scalar(text("SHOW search_path"))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "0011")
        for number, code in [("HEAD", "fc001"), ("MEMBER", "fc001"), ("ARCHIVED", "fc042")]:
            connection.execute(insert(Policy), {"policy_number": number, "f_code": "fc-original", "address": "Exact\nAddress", "mobile": "000123"})
            connection.execute(insert(PolicyMetadata), {"policy_number": number, "fc_code": code, "version": 7})
        connection.execute(text("UPDATE policy_metadata SET deleted_at = CURRENT_TIMESTAMP WHERE policy_number = 'ARCHIVED'"))
        connection.execute(text("UPDATE workspaces SET last_fc_number = 800"))
        connection.execute(text("""
            INSERT INTO family_heads (f_code_key, f_code, policy_number, revision, chosen_at, chosen_by)
            VALUES (encode(sha256(convert_to('fc001', 'UTF8')), 'hex'), 'fc001', 'HEAD', 'keep-revision', CURRENT_TIMESTAMP, 'owner')
        """))
        before_policies = connection.execute(text("SELECT * FROM policies ORDER BY policy_number")).all()
        before_metadata = [dict(row) for row in connection.execute(text("SELECT * FROM policy_metadata ORDER BY policy_number")).mappings()]
        command.upgrade(config, "head")
        assert connection.execute(text("SELECT * FROM policies ORDER BY policy_number")).all() == before_policies
        after_metadata = [dict(row) for row in connection.execute(text("SELECT * FROM policy_metadata ORDER BY policy_number")).mappings()]
        assert after_metadata == [{**row, "fc_code": row["fc_code"].upper()} for row in before_metadata]
        head = connection.execute(text("SELECT f_code, f_code_key, revision, policy_number FROM family_heads")).one()
        assert tuple(head) == ("FC001", hashlib.sha256(b"FC001").hexdigest(), "keep-revision", "HEAD")
        assert connection.scalar(text("SELECT last_fc_number FROM workspaces")) == 800
        # Old clients and trusted recovery code may still supply lowercase; the
        # stored value stays uppercase and a case-only update keeps the head.
        connection.execute(text("UPDATE policy_metadata SET fc_code = 'fc001' WHERE policy_number = 'HEAD'"))
        assert connection.scalar(text("SELECT revision FROM family_heads")) == "keep-revision"
        connection.execute(insert(Policy), {"policy_number": "NEXT"})
        connection.execute(insert(PolicyMetadata), {"policy_number": "NEXT"})
        assert connection.scalar(text("SELECT fc_code FROM policy_metadata WHERE policy_number = 'NEXT'")) == "FC00801"
        connection.execute(text("SELECT set_config('search_path', :original, true)"), {"original": original})
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


def test_lowercase_inputs_are_accepted_but_stored_returned_and_exported_uppercase(client):
    first = create(client, "FIRST")
    assert move(client, [first], "fc00900").json()["destination_fc_code"] == "FC00900"
    joined = create(client, "JOINED", fc_code="fc00900")
    assert joined["fc_code"] == "FC00900"
    assert client.get("/api/v1/fc-code-transfers/candidates?fc_code=fc00900").json()["total"] == 2
    assert client.get("/api/v1/family-members?fc_code=fc00900").json()["total"] == 1
