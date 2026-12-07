import io
from concurrent.futures import ThreadPoolExecutor

import pdfplumber
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.models import FamilyHead, Membership
from tests.pdf_factory import example, make_pdf
from tests.test_families import create
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/family-heads"
PERIOD = {"date_from": "2026-11-01", "date_to": "2026-11-30"}


def choose(client, number, code="FC00001", revision=None, version=1, **kwargs):
    return client.post(ENDPOINT, json={"policy_number": number, "expected_version": version,
                                      "expected_fc_code": code, "expected_head_revision": revision}, **kwargs)


def register(client, **kwargs):
    response = client.get("/api/v1/policies", **kwargs)
    assert response.status_code == 200, response.text
    return {p["values"]["policy_number"]: p for p in response.json()["items"]}


def test_choose_replace_roles_order_and_audit_preserve_policy_values(client, postgres_engine):
    for number, name in [("A", "Alice"), ("Z", "Zoya")]:
        create(client, number, family="FC00001", policy_holder=name, total_premium="001.20")
    create(client, "NONE", policy_holder="No code")
    originals = register(client)
    assert register(client)["A"]["family_role"] is None
    selected = choose(client, "Z")
    assert selected.status_code == 200, selected.text
    head = selected.json()
    policies = register(client)
    assert policies["Z"]["family_role"] == "head" and policies["A"]["family_role"] == "member"
    assert policies["NONE"]["family_role"] == "head"
    assert policies["NONE"]["family_head"]["automatic"] is True
    assert policies["Z"]["family_head"] == {k: value for k, value in head.items() if k != "fc_code"}
    for number, original in originals.items():
        assert policies[number]["values"] == original["values"]
        assert policies[number]["metadata"] == original["metadata"]
    family = client.get("/api/v1/families?search=Alice").json()["items"][0]
    assert [p["values"]["policy_number"] for p in family["policies"]] == ["Z", "A"]
    assert family["family_head"]["name"] == "Zoya"
    assert family["total_premium"] == "2.40"
    # Saving the current choice again does not create duplicate history.
    assert choose(client, "Z", revision=head["revision"]).json() == head
    replaced = choose(client, "A", revision=head["revision"])
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["revision"] != head["revision"]
    assert register(client)["Z"]["family_role"] == "member"
    history = client.get("/api/v1/policies/A/history").json()["items"][0]
    assert history["action"] == "choose_family_head"
    assert history["before"]["family_head_policy_number"] == "Z"
    assert history["after"]["family_head_policy_number"] == "A"
    with Session(postgres_engine) as session:
        assert len(session.scalars(select(FamilyHead)).all()) == 1


def test_dialog_filters_expand_whole_active_family_and_paginate_families(client):
    create(client, "001", family="FC00001", policy_holder="Asha", agent_code="A")
    create(client, "002", family="FC00001", policy_holder="Zoya", agent_code="B")
    create(client, "003", family="FC00002", policy_holder="Asha Other")
    create(client, "004", family="FC00001", policy_holder="Archived")
    create(client, "005", policy_holder="Asha Unlinked")
    client.delete("/api/v1/policies/004?expected_version=1")
    result = client.get(ENDPOINT + "/candidates", params={"name": "aShA", "policy_number": "01", "fc_code": "001"}).json()
    assert result["total"] == 1
    assert {p["values"]["policy_number"] for p in result["items"][0]["policies"]} == {"001", "002"}
    # Name and number must match the same policy, rather than different relatives.
    assert client.get(ENDPOINT + "/candidates?name=Asha&policy_number=002").json()["total"] == 0
    assert client.get(ENDPOINT + "/candidates?name=%25_").json()["total"] == 0
    page1 = client.get(ENDPOINT + "/candidates?limit=1").json()
    page2 = client.get(ENDPOINT + "/candidates?limit=1&offset=1").json()
    assert page1["total"] == page2["total"] == 3
    assert page1["items"][0]["fc_code"] != page2["items"][0]["fc_code"]


@pytest.mark.parametrize('search', ['  aShA  ', '001', 'fc00001', '9876543210', '(98765) 43210', '76543'])
def test_single_search_matches_names_numbers_codes_and_phones_and_expands_family(client, search):
    create(client, '001', family='FC00001', policy_holder='Asha', mobile='+91 (98765)-43210', agent_code='A')
    create(client, '002', family='FC00001', policy_holder='Zoya', agent_code='B')
    create(client, '003', family='FC00002', policy_holder='Other', address='Asha 9876543210')
    create(client, '004', family='FC00003', policy_holder='Asha Archived', mobile='9876543210')
    assert client.delete('/api/v1/policies/004?expected_version=1').status_code == 200
    response = client.get(ENDPOINT + '/candidates', params={'search': search})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['total'] == 1
    family = result['items'][0]
    assert {p['values']['policy_number'] for p in family['policies']} == {'001', '002'}
    assert family['matching_policy_count'] == (2 if search in ['fc00001', '001'] else 1)
    if search in ['9876543210', '(98765) 43210', '76543']:
        assert family['policies'][0]['matched_fields'] == ['mobile']
    assert client.get(ENDPOINT + '/candidates', params={'search': search, 'fc_code': 'FC00002'}).json()['total'] == 0


@pytest.mark.parametrize('search', ['%', '_', 'No such family'])
def test_single_family_search_escapes_wildcards_and_handles_no_matches(client, search):
    create(client, '001', family='FC00001', policy_holder='Asha', mobile='1234567890')
    result = client.get(ENDPOINT + '/candidates', params={'search': search}).json()
    assert result['total'] == 0 and result['items'] == []


def test_due_family_head_outside_period_agency_and_search_does_not_expand_rows_or_totals(client):
    create(client, "HEAD", family="FC00001", policy_holder="Zoya Head", fup_date="01/12/2026", agent_code="B", total_premium="9000")
    create(client, "DUE", family="FC00001", policy_holder="Alice Due", fup_date="04/11/2026", agent_code="A", total_premium="123.45")
    assert choose(client, "HEAD").status_code == 200
    params = {**PERIOD, "agent_code": "A", "search": "Alice"}
    result = client.get("/api/v1/due-list/families", params=params).json()
    family = result["items"][0]
    assert family["name"] == "Zoya Head" and family["family_head"]["policy_number"] == "HEAD"
    assert family["policy_count"] == result["policy_total"] == 1
    assert family["total_premium"] == "123.45"
    assert [p["values"]["policy_number"] for p in family["policies"]] == ["DUE"]
    response = client.get("/api/v1/due-list/download", params={**params, "view": "family"})
    assert response.status_code == 200, response.text
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        content = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "FC00001 | Zoya Head" in content
    assert "9000" not in content and "123.45" in content and "Total policies: 1" in content
    # Once due, the head is first even under another row sort direction.
    client.patch("/api/v1/policies/HEAD", json={"expected_version": 1, "values": {"fup_date": "30/11/2026"}})
    family = client.get("/api/v1/due-list/families", params={**PERIOD, "sort_by": "policy_number"}).json()["items"][0]
    assert [p["values"]["policy_number"] for p in family["policies"]] == ["HEAD", "DUE"]


@pytest.mark.parametrize("change", ["transfer", "archive"])
def test_moving_or_archiving_head_clears_choice_without_revival(client, change):
    create(client, "HEAD", family="FC00001", policy_holder="Head")
    create(client, "MEMBER", family="FC00001")
    assert choose(client, "HEAD").status_code == 200
    if change == "archive":
        assert client.delete("/api/v1/policies/HEAD?expected_version=1").status_code == 200
        assert register(client)["MEMBER"]["family_head"]["automatic"] is True
        assert client.post("/api/v1/policies/HEAD/restore", json={"expected_version": 2}).status_code == 200
    else:
        result = client.post("/api/v1/fc-code-transfers", json={"destination_fc_code": "FC00002", "policies": [{"policy_number": "HEAD", "expected_version": 1, "expected_fc_code": "FC00001"}]})
        assert result.status_code == 200, result.text
        assert register(client)["MEMBER"]["family_head"]["automatic"] is True
        result = client.post("/api/v1/fc-code-transfers", json={"destination_fc_code": "FC00001", "policies": [{"policy_number": "HEAD", "expected_version": 2, "expected_fc_code": "FC00002"}]})
        assert result.status_code == 200
    assert register(client)["MEMBER"]["family_head"] is None
    assert register(client)["HEAD"]["family_head"] is None


def test_name_edits_new_members_and_exact_code_matching(client):
    create(client, "HEAD", family="FC00001", policy_holder="Original")
    assert choose(client, "HEAD").status_code == 200
    client.patch("/api/v1/policies/HEAD", json={"expected_version": 1, "values": {"policy_holder": "Renamed"}})
    create(client, "NEW", family="FC00001")
    create(client, "OTHER", family="FC00002")
    create(client, "SPACE", family="FC00003")
    items = register(client)
    assert items["NEW"]["family_role"] == "member"
    assert items["NEW"]["family_head"]["name"] == "Renamed"
    for number in ("OTHER", "SPACE"):
        assert items[number]["family_head"]["policy_number"] == number
        assert items[number]["family_head"]["automatic"] is True


def test_long_exact_family_codes_fit_the_head_index(client):
    # Source fields support 10,000 characters; avoid indexing that whole text.
    import hashlib

    code = "".join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(157))[:10000]
    create(client, "HEAD", f_code=code, family="FC00001")
    create(client, "MEMBER", f_code=code, family="FC00001")
    response = choose(client, "HEAD", code="FC00001")
    assert response.status_code == 200, response.text
    assert register(client)["MEMBER"]["family_role"] == "member"


def test_imported_f_code_changes_preserve_fc_family_head(client):
    create(client, "000000001", **{k: v for k, v in example("000000001", f_code="FC00001").items() if k != "policy_number"})
    assert choose(client, "000000001").status_code == 200
    response = client.post("/api/v1/imports", files=[("files", ("move.pdf", make_pdf([example("000000001", f_code="FC00002")]), "application/pdf"))])
    assert response.status_code == 200, response.text
    import_id = response.json()["files"][0]["import_id"]
    preview = client.get(f"/api/v1/imports/{import_id}").json()
    row = preview["rows"][0]
    result = client.post(f"/api/v1/imports/{import_id}/commit", json={"decisions": [{"row_id": row["row_id"], "action": "apply", "expected_version": 1}]})
    assert result.status_code == 200, result.text
    policy = register(client)["000000001"]
    assert policy["values"]["f_code"] == "FC00002" and policy["family_role"] == "head"


def test_stale_family_policy_and_invalid_choices_fail_without_changes(client):
    create(client, "A", family="FC00001")
    create(client, "B", family="FC00001")
    create(client, "BLANK")
    assert choose(client, "BLANK", code="").status_code == 422
    assert choose(client, "MISSING").status_code == 404
    assert choose(client, "A", code="FC00999").status_code == 409
    assert choose(client, "A", version=7).status_code == 409
    assert choose(client, "A").status_code == 200
    assert choose(client, "B").status_code == 409
    assert register(client)["A"]["family_role"] == "head"
    assert client.get(ENDPOINT + "/candidates", headers={"Authorization": ""}).status_code == 401
    assert choose(client, "A", headers={"Authorization": ""}).status_code == 401
    client.delete("/api/v1/policies/B?expected_version=1")
    assert choose(client, "B").status_code == 409


def test_concurrent_choices_accept_only_one_reviewed_snapshot(client):
    for number in ["A", "B"]:
        create(client, number, family="FC00001")
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda number: choose(client, number), ["A", "B"]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert sorted(p["family_role"] for p in register(client).values()) == ["head", "member"]


def test_identical_codes_and_policy_numbers_are_private_and_viewers_cannot_choose(client, accounts, postgres_engine):
    for actor in ["alice", "bob"]:
        workspace(client, accounts, actor)
        for number in ["A", "B"]:
            assert client.post("/api/v1/policies", headers=accounts(actor), json={"policy_number": number, "f_code": "Imported", "policy_holder": actor, **({"fc_code": "FC00001"} if number == "B" else {})}).status_code == 201
    assert choose(client, "A", headers=accounts("alice")).status_code == 200
    assert register(client, headers=accounts("bob"))["A"]["family_head"] is None
    assert choose(client, "B", headers=accounts("bob")).status_code == 200
    assert register(client, headers=accounts("alice"))["A"]["family_role"] == "head"
    assert register(client, headers=accounts("bob"))["B"]["family_role"] == "head"
    alice = workspace(client, accounts, "alice")
    assert client.get(ENDPOINT + "/candidates", headers=accounts("bob", alice)).status_code == 403
    with Session(postgres_engine) as session:
        session.get(Membership, (alice, "alice")).role = "viewer"
        session.commit()
    assert client.get(ENDPOINT + "/candidates", headers=accounts("alice")).status_code == 200
    assert choose(client, "B", headers=accounts("alice")).status_code == 403


def test_delete_all_policies_removes_head_choices(client, postgres_engine):
    create(client, "A", family="FC00001")
    assert choose(client, "A").status_code == 200
    result = client.request(
        "DELETE", "/api/v1/maintenance/policies", json={"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 1})
    assert result.status_code == 200, result.text
    with Session(postgres_engine) as session:
        assert session.scalar(select(FamilyHead)) is None


def test_single_active_policy_is_automatic_head_with_live_contact_and_no_read_writes(client, postgres_engine):
    create(client, "ONLY", policy_holder="Aadiv", address="Line one\nLine two", mobile="009855756256")
    before_metadata = client.get("/api/v1/policies/ONLY").json()["metadata"]
    policy = register(client)["ONLY"]
    assert policy["family_role"] == "head"
    assert policy["family_head"] == {"policy_number": "ONLY", "name": "Aadiv", "address": "Line one\nLine two",
                                     "mobile": "009855756256", "revision": None, "automatic": True}
    assert policy["metadata"] == before_metadata
    family = client.get("/api/v1/families").json()["items"][0]
    assert family["family_head"] == policy["family_head"]
    with Session(postgres_engine) as session:
        assert session.scalar(select(FamilyHead)) is None
    assert len(client.get("/api/v1/policies/ONLY/history").json()["items"]) == 1
    assert client.patch("/api/v1/policies/ONLY", json={"expected_version": 1, "values": {"mobile": "000123", "address": "Updated address"}}).status_code == 200
    contact = register(client)["ONLY"]["family_head"]
    assert contact["address"] == "Updated address" and contact["mobile"] == "000123"


def test_singleton_rule_counts_whole_family_across_agencies_search_and_due_filters(client):
    create(client, "A", family="FC00001", agent_code="A", policy_holder="Alice", fup_date="01/11/2026")
    create(client, "B", family="FC00001", agent_code="B", policy_holder="Bob", fup_date="01/12/2026")
    for path in ("/api/v1/families?agent_code=A&search=Alice", "/api/v1/policies?agent_code=A&search=Alice",
                 "/api/v1/due-list/families?date_from=2026-11-01&date_to=2026-11-30&agent_code=A"):
        response = client.get(path)
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        assert item["family_head"] is None
    assert client.delete("/api/v1/policies/B?expected_version=1").status_code == 200
    item = client.get("/api/v1/families?include_archived=true").json()["items"][0]
    assert item["family_head"]["policy_number"] == "A" and item["family_head"]["automatic"] is True
    assert client.delete("/api/v1/policies/A?expected_version=1").status_code == 200
    assert client.get("/api/v1/families?include_archived=true").json()["items"][0]["family_head"] is None


def test_head_contact_outside_selected_agency_is_not_taken_from_visible_member(client):
    create(client, "HEAD", family="FC00001", policy_holder="Head person", address="Head address", mobile="000111", agent_code="B")
    create(client, "MEMBER", family="FC00001", address="Member address", mobile="000222", agent_code="A")
    assert choose(client, "HEAD").status_code == 200
    family = client.get("/api/v1/families?agent_code=A").json()["items"][0]
    assert family["policy_count"] == 1 and family["family_head"]["automatic"] is False
    assert family["family_head"]["address"] == "Head address"
    assert family["family_head"]["mobile"] == "000111"
    assert [p["values"]["policy_number"] for p in family["policies"]] == ["MEMBER"]


def test_automatic_head_recomputed_when_membership_changes_and_manual_choice_wins(client):
    create(client, "FIRST", family="FC00001")
    assert register(client)["FIRST"]["family_head"]["automatic"] is True
    create(client, "SECOND", fc_code="fc00001")
    assert register(client)["FIRST"]["family_head"] is None
    assert choose(client, "FIRST", code="fc00001").status_code == 200
    create(client, "THIRD", fc_code="fc00001")
    assert register(client)["THIRD"]["family_head"]["policy_number"] == "FIRST"
    assert register(client)["THIRD"]["family_head"]["automatic"] is False


@pytest.mark.parametrize("numbers", [["MEMBER"], ["SINGLE"], ["MEMBER", "SINGLE", "AMBIGUOUS"], []])
def test_head_attachment_uses_one_read_for_manual_and_automatic_families(client, postgres_engine, numbers):
    from app.family_heads import attach_family_heads
    from app.models import DEFAULT_WORKSPACE_ID
    from app.workspace_session import WorkspaceSession

    create(client, "MEMBER", family="FC00001", agent_code="A")
    create(client, "HEAD", family="FC00001", agent_code="B", policy_holder="Selected head", address="Head address", mobile="000123")
    create(client, "SINGLE", family="FC00002", policy_holder="Automatic head")
    create(client, "AMBIGUOUS", family="FC00003", agent_code="A")
    create(client, "OTHER", family="FC00003", agent_code="B")
    assert choose(client, "HEAD").status_code == 200
    policies = register(client)
    records = [policies[number] for number in numbers]
    records.append({"fc_code": "", "values": {"policy_number": "BLANK"}})
    statements = []

    def capture(conn, cursor, statement, parameters, context, many):
        statements.append(statement)

    event.listen(postgres_engine, "before_cursor_execute", capture)
    try:
        with WorkspaceSession(bind=postgres_engine, workspace_id=DEFAULT_WORKSPACE_ID) as session:
            assert attach_family_heads(session, records) is records
    finally:
        event.remove(postgres_engine, "before_cursor_execute", capture)
    assert len(statements) == (1 if numbers else 0)
    assert all(sql.startswith("SELECT") and "FOR UPDATE" not in sql for sql in statements)
    attached = {record["values"]["policy_number"]: record for record in records}
    if "MEMBER" in attached:
        assert attached["MEMBER"]["family_head"] == policies["HEAD"]["family_head"]
        assert attached["MEMBER"]["family_head"]["automatic"] is False
        assert attached["MEMBER"]["family_role"] == "member"
    if "SINGLE" in attached:
        assert attached["SINGLE"]["family_head"]["automatic"] is True
        assert attached["SINGLE"]["family_role"] == "head"
    if "AMBIGUOUS" in attached:
        assert attached["AMBIGUOUS"]["family_head"] is None
    assert attached["BLANK"]["family_head"] is None
