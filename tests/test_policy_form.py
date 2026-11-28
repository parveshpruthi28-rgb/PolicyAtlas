import pytest

from tests.test_families import create
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/family-members"


def test_members_require_exact_code_and_exclude_archives_across_agencies(client):
    for number, code, agency, name in [("001", "FC00001", "0007", "Alice"),
                                      ("002", "FC00001", "Others", "Zoya"),
                                      ("003", "FC00003", "0007", "Wrong case"),
                                      ("004", "FC00004", "0007", "Different code"),
                                      ("005", "FC00001", "0007", "Archived")]:
        create(client, number, family=code, agent_code=agency, policy_holder=name,
               mobile="000123", address="Line 1\nLine 2", email="a@example.test")
    client.delete("/api/v1/policies/005?expected_version=1")
    response = client.get(ENDPOINT, params={"fc_code": "FC00001"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == 2
    assert [p["policy_number"] for p in result["items"]] == ["001", "002"]
    assert result["items"][0] == {"policy_number": "001", "policy_holder": "Alice", "mobile": "000123",
                                  "address": "Line 1\nLine 2", "email": "a@example.test",
                                  "date_of_birth": "", "policy_count": 1}
    for code in ["", " \t", "F00", "%_", "' OR true --"]:
        assert client.get(ENDPOINT, params={"fc_code": code}).json()["items"] == []


def test_identical_members_are_deduplicated_but_conflicting_contacts_remain_choices(client):
    for number in ["001", "002"]:
        create(client, number, family="FC00001", policy_holder="Alice", date_of_birth="02/03/1980", mobile="00123")
    create(client, "003", family="FC00001", policy_holder="Alice", date_of_birth="02/03/1980", mobile="999")
    create(client, "004", family="FC00001", policy_holder="Alice", date_of_birth="02/03/1990", mobile="00123")
    pages = [client.get(ENDPOINT, params={"fc_code": "FC00001", "offset": index, "limit": 1}).json() for index in range(3)]
    assert all(page["total"] == 3 for page in pages)
    assert [page["items"][0]["policy_number"] for page in pages] == ["001", "003", "004"]
    assert pages[0]["items"][0]["policy_count"] == 2
    assert client.get(ENDPOINT, params={"fc_code": "FC00001", "offset": 10}).json()["items"] == []


def test_dropdown_sources_are_scoped_to_private_registers(client, accounts):
    alice = workspace(client, accounts, "alice")
    for actor, name, mode, agency in [("alice", "Alice Private", "CUSTOM", "001"),
                                       ("bob", "Bob Private", "MLY", "Others")]:
        result = client.post("/api/v1/policies", headers=accounts(actor), json={
            "policy_number": "SAME", "f_code": "Imported", "policy_holder": name, "mode": mode, "agent_code": agency,
        })
        assert result.status_code == 201
        result = client.get(ENDPOINT, params={"fc_code": "FC00001"}, headers=accounts(actor)).json()
        assert result["total"] == 1 and result["items"][0]["policy_holder"] == name
        assert client.get("/api/v1/payment-modes", headers=accounts(actor)).json()["items"] == [mode]
        assert client.get("/api/v1/agent-codes", headers=accounts(actor)).json()["items"] == [agency]
    for path in [ENDPOINT + "?family=F1", "/api/v1/payment-modes"]:
        assert client.get(path, headers=accounts("bob", alice)).status_code == 403
        assert client.get(path, headers={"Authorization": ""}).status_code == 401


def test_mode_choices_keep_original_strings_and_archived_modes(client):
    for number, mode in [("A", "M"), ("B", "M"), ("C", " MLY "), ("D", "CUSTOM"), ("E", " \t")]:
        create(client, number, mode=mode)
    client.delete("/api/v1/policies/D?expected_version=1")
    assert client.get("/api/v1/payment-modes").json()["items"] == [" MLY ", "CUSTOM", "M"]


@pytest.mark.parametrize("params", [{}, {"fc_code": "FC00001", "limit": 0}, {"fc_code": "FC00001", "limit": 201},
                                    {"fc_code": "FC00001", "offset": -1}, {"fc_code": "x" * 10001}])
def test_member_lookup_validates_limits(client, params):
    assert client.get(ENDPOINT, params=params).status_code == 422
