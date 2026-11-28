import pytest
from sqlalchemy import text

from app.schemas import POLICY_FIELDS

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/families"


def create(client, number, *, family=None, **values):
    response = client.post("/api/v1/policies", json={"policy_number": number, **values})
    assert response.status_code == 201, response.text
    if family:
        # Explicit fixture family assignment, separate from imported F Code.
        with client.app.state.engine.begin() as connection:
            connection.execute(text("UPDATE policy_metadata SET fc_code = :code WHERE policy_number = :number AND workspace_id = :workspace"),
                               {"code": family, "number": number, "workspace": response.json().get("workspace_id", "00000000-0000-0000-0000-000000000001")})
        return client.get(f"/api/v1/policies/{number}").json()
    return response.json()


def families(client, **params):
    response = client.get(ENDPOINT, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def numbers(group):
    return {policy["values"]["policy_number"] for policy in group["policies"]}


@pytest.fixture
def household(client):
    create(client, "001", family="FC00001", policy_holder="Asha", mobile="+91 (98765)-43210",
           address="Green Lane", total_premium="00123.00")
    create(client, "002", family="FC00001", policy_holder="Ravi", mobile="000001")
    create(client, "003", family="FC00002", policy_holder="Asha Other")
    create(client, "004", policy_holder="Asha Unlinked")
    create(client, "005", policy_holder="Unrelated Unlinked")
    create(client, "006",  policy_holder="Whitespace Code")


def test_matching_policy_expands_family_and_keeps_unlinked_records_separate(client, household):
    result = families(client, search="aShA")
    assert result["total"] == 3
    groups = {group["id"]: group for group in result["items"]}
    assert set(groups) == {"family:FC00001", "family:FC00002", "family:FC00004"}
    family = groups["family:FC00001"]
    assert numbers(family) == {"001", "002"}
    assert family["policy_count"] == 2 and family["matching_policy_count"] == 1
    matched, relative = family["policies"]
    assert matched["matches_search"] is True
    assert matched["matched_fields"] == ["policy_holder"]
    assert matched["values"]["total_premium"] == "00123.00"
    assert relative["matches_search"] is False and relative["matched_fields"] == []
    assert groups["family:FC00004"]["fc_code"] == "FC00004"
    assert numbers(groups["family:FC00004"]) == {"004"}


@pytest.mark.parametrize("field", POLICY_FIELDS)
def test_every_policy_field_can_find_the_entire_family(client, field):
    values = {"f_code": "Imported", field: "Needle"}
    number = values.pop("policy_number", "001")
    create(client, number, family="FC00001", **values)
    create(client, "002", family="FC00001", policy_holder="Relative")
    result = families(client, search="needle")
    assert result["total"] == 1
    assert numbers(result["items"][0]) == {number, "002"}
    matched = next(policy for policy in result["items"][0]["policies"] if policy["values"]["policy_number"] == number)
    assert field in matched["matched_fields"]


@pytest.mark.parametrize("search", ["9876543210", "(98765) 43210", "+91-98765-43210", "001"])
def test_phone_formatting_and_policy_number_search(client, household, search):
    result = families(client, search=search)
    family = next(group for group in result["items"] if group["fc_code"] == "FC00001")
    assert numbers(family) == {"001", "002"}
    assert family["matching_policy_count"] >= 1


def test_browsing_and_pagination_keep_whole_families(client, household):
    result = families(client)
    assert result["total"] == 5
    assert sum(group["policy_count"] for group in result["items"]) == 6
    assert all(not policy["matches_search"] for group in result["items"] for policy in group["policies"])
    assert numbers(next(group for group in result["items"] if group["id"] == "family:FC00006")) == {"006"}
    pages = [families(client, search="Asha", limit=1, offset=offset) for offset in range(3)]
    assert all(page["total"] == 3 and len(page["items"]) == 1 for page in pages)
    assert len({page["items"][0]["id"] for page in pages}) == 3
    assert numbers(pages[0]["items"][0]) == {"001", "002"}
    assert families(client, offset=100)["items"] == []


def test_imported_codes_do_not_control_family_membership(client):
    for number, code in [("001", "F001"), ("002", "F001"), ("003", "F001 "), ("004", "family:F001")]:
        create(client, number, f_code=code)
    result = families(client)
    assert result["total"] == 4
    assert all(group["policy_count"] == 1 for group in result["items"])
    assert {group["fc_code"] for group in result["items"]} == {"FC00001", "FC00002", "FC00003", "FC00004"}


def test_archived_match_does_not_expose_family_unless_requested(client):
    create(client, "001", family="FC00001", policy_holder="Archived match")
    create(client, "002", family="FC00001", policy_holder="Active relative")
    assert client.delete("/api/v1/policies/001?expected_version=1").status_code == 200
    assert families(client, search="Archived match")["total"] == 0
    active = families(client, search="Active relative")["items"][0]
    assert numbers(active) == {"002"}
    included = families(client, search="Archived match", include_archived=True)["items"][0]
    assert numbers(included) == {"001", "002"}
    assert included["matching_policy_count"] == 1
    assert next(p for p in included["policies"] if p["matches_search"])["metadata"]["deleted_at"]


def test_search_wildcards_are_literal_and_no_results_are_empty(client):
    create(client, "001", family="FC00001", address=r"100%_literal\text")
    create(client, "002", family="FC00002", address="100ABliteral text")
    assert families(client, search="%_")["total"] == 1
    assert families(client, search=r"\text")["total"] == 1
    assert families(client, search="' OR true --")["items"] == []
    assert families(client, search="nothing matches")["total"] == 0


def test_family_results_follow_policy_edits(client, household):
    assert client.post("/api/v1/fc-code-transfers", json={"destination_fc_code": "FC00002", "policies": [{"policy_number": "002", "expected_version": 1, "expected_fc_code": "FC00001"}]}).status_code == 200
    assert numbers(families(client, search="Green Lane")["items"][0]) == {"001"}
    assert numbers(families(client, search="Ravi")["items"][0]) == {"002", "003"}


def test_family_endpoint_requires_authentication(client):
    assert client.get(ENDPOINT, headers={"Authorization": ""}).status_code == 401
    assert client.get(ENDPOINT, headers={"Authorization": "Bearer wrong"}).status_code == 401


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 51}, {"offset": -1}, {"search": "x" * 201}])
def test_family_parameters_are_bounded(client, params):
    assert client.get(ENDPOINT, params=params).status_code == 422


def test_family_premium_sums_all_relatives_without_changing_source_text(client):
    create(client, "001", family="FC00001", policy_holder="Find me", total_premium="00123.10")
    create(client, "002", family="FC00001", total_premium="1,23,456.20")
    create(client, "003", family="FC00001", total_premium="0.001")
    create(client, "004", family="FC00002", total_premium="999.00")
    group = families(client, search="Find me", limit=1)["items"][0]
    assert group["total_premium"] == "123579.301"
    assert group["premium_unavailable_count"] == 0
    assert group["matching_policy_count"] == 1
    original = next(p for p in group["policies"] if p["values"]["policy_number"] == "001")
    assert original["values"]["total_premium"] == "00123.10"
    assert client.delete("/api/v1/policies/002?expected_version=1").status_code == 200
    assert families(client, search="Find me")["items"][0]["total_premium"] == "123.101"
    assert families(client, search="Find me", include_archived=True)["items"][0]["total_premium"] == "123579.301"
    assert client.post("/api/v1/fc-code-transfers", json={"destination_fc_code": "FC00002", "policies": [{"policy_number": "003", "expected_version": 1, "expected_fc_code": "FC00001"}]}).status_code == 200
    assert families(client, search="Find me")["items"][0]["total_premium"] == "123.10"


def test_unavailable_premiums_are_flagged_and_blank_fcodes_stay_separate(client):
    amounts = ["10.10", "1,234.20", "", "N/A", "NaN", "Infinity", "1e3", "12,34", "1.2.3"]
    for index, amount in enumerate(amounts):
        create(client, str(index), family="FC00001", total_premium=amount)
    group = families(client, search="FC00001")["items"][0]
    assert group["total_premium"] == "1244.30"
    assert group["premium_unavailable_count"] == 7
    create(client, "blank1", total_premium="50")
    create(client, "blank2", total_premium="unknown")
    groups = {g["id"]: g for g in families(client)["items"]}
    assert groups["family:" + client.get("/api/v1/policies/blank1").json()["fc_code"]]["total_premium"] == "50.00"
    assert groups["family:" + client.get("/api/v1/policies/blank2").json()["fc_code"]]["total_premium"] == "0.00"
    assert groups["family:" + client.get("/api/v1/policies/blank2").json()["fc_code"]]["premium_unavailable_count"] == 1
