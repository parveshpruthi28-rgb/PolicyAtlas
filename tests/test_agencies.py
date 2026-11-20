import pytest

from tests.test_families import create, families, numbers

pytestmark = pytest.mark.integration


@pytest.fixture
def agency_policies(client):
    for number, code, name, premium in [
        ("001", "0007", "Search me", "10.10"),
        ("002", "0007", "Relative", "20.20"),
        ("003", "B02", "Other agency", "999"),
        ("004", "", "Blank", "5"),
        ("005", " \t\n", "Whitespace", "6"),
        ("006", "0007 ", "Exact code", "7"),
        ("007", "all", "Literal all", "8"),
        ("008", "%_", "Literal wildcard", "9"),
        ("009", "ARCHIVED", "Archive only", "50"),
    ]:
        create(client, number, agent_code=code, policy_holder=name, family="FC001", total_premium=premium)
    assert client.delete("/api/v1/policies/009?expected_version=1").status_code == 200


def test_agent_options_are_distinct_exact_and_include_archived_and_blank_codes(client, agency_policies):
    create(client, "010", agent_code="0007")
    result = client.get("/api/v1/agent-codes")
    assert result.status_code == 200
    assert result.json() == {"items": ["%_", "0007", "0007 ", "ARCHIVED", "B02", "all"],
                             "has_unassigned": True}


def test_empty_agent_options(client):
    assert client.get("/api/v1/agent-codes").json() == {"items": [], "has_unassigned": False}


def test_manual_others_policies_are_saved_and_filtered_separately(client):
    saved = create(client, "MISC001", agent_code="Others", policy_holder="Miscellaneous policy",
                   family="FC001", total_premium="00125.00")
    create(client, "AGENCY001", agent_code="0007", family="FC001", total_premium="500")
    create(client, "BLANK001", agent_code="", family="FC001", total_premium="50")
    assert saved["values"]["agent_code"] == "Others"
    assert client.get("/api/v1/policies/MISC001").json()["values"]["total_premium"] == "00125.00"
    assert client.get("/api/v1/agent-codes").json() == {"items": ["0007", "Others"], "has_unassigned": True}
    response = client.get("/api/v1/policies", params={"agent_code": "Others"})
    assert response.status_code == 200
    assert [row["values"]["policy_number"] for row in response.json()["items"]] == ["MISC001"]
    assert client.get("/api/v1/policies", params={"without_agent_code": True}).json()["items"][0]["values"]["policy_number"] == "BLANK001"
    group = families(client, agent_code="Others")["items"][0]
    assert numbers(group) == {"MISC001"}
    assert group["total_premium"] == "125.00"


def test_policy_filter_is_exact_and_combines_with_search_archive_and_pagination(client, agency_policies):
    def policies(**params):
        response = client.get("/api/v1/policies", params=params)
        assert response.status_code == 200
        return response.json()

    assert policies()["total"] == 8
    result = policies(agent_code="0007", limit=1, offset=1)
    assert result["total"] == 2
    assert result["items"][0]["values"]["policy_number"] == "002"
    assert policies(agent_code="0007", search="Search me")["total"] == 1
    assert policies(agent_code="0007", search="Other agency")["total"] == 0
    assert policies(agent_code="%_")["total"] == 1
    assert policies(agent_code="all")["total"] == 1
    assert policies(agent_code="0007 ")["total"] == 1
    assert policies(agent_code="b02")["total"] == 0
    assert policies(agent_code="ARCHIVED")["total"] == 0
    assert policies(agent_code="ARCHIVED", include_archived=True)["total"] == 1
    blank = policies(without_agent_code=True)
    assert {p["values"]["policy_number"] for p in blank["items"]} == {"004", "005"}


def test_family_expansion_search_and_totals_are_scoped_to_agency(client, agency_policies):
    group = families(client, agent_code="0007", search="Search me")["items"][0]
    assert numbers(group) == {"001", "002"}
    assert group["policy_count"] == 2 and group["matching_policy_count"] == 1
    assert group["total_premium"] == "30.30"
    assert families(client, agent_code="B02", search="Search me")["total"] == 0
    blank = families(client, without_agent_code=True)["items"][0]
    assert numbers(blank) == {"004", "005"}
    assert blank["total_premium"] == "11.00"
    assert families(client, agent_code="ARCHIVED")["total"] == 0
    assert families(client, agent_code="ARCHIVED", include_archived=True)["items"][0]["total_premium"] == "50.00"
    assert families(client, agent_code="missing")["items"] == []
    assert families(client)["items"][0]["policy_count"] == 8


@pytest.mark.parametrize("path", ["/api/v1/policies", "/api/v1/families"])
def test_agency_filter_validation(client, path):
    assert client.get(path, params={"agent_code": "0007", "without_agent_code": True}).status_code == 422
    assert client.get(path, params={"agent_code": "x" * 10001}).status_code == 422


def test_agent_options_require_authentication(client):
    assert client.get("/api/v1/agent-codes", headers={"Authorization": ""}).status_code == 401
