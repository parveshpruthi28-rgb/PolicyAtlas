from datetime import date

import pytest
from sqlalchemy import event, text

from tests.test_families import create
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/policies"


@pytest.fixture(autouse=True)
def status_clock(monkeypatch):
    monkeypatch.setattr("app.policy_status.current_date", lambda: date(2026, 11, 9))


def search(client, value, **params):
    response = client.get(ENDPOINT, params={"search": value, **params})
    assert response.status_code == 200, response.text
    return response.json()


def numbers(result):
    return [item["values"]["policy_number"] for item in result["items"]]


def test_fcode_search_is_case_insensitive_literal_and_keeps_other_fields(client):
    create(client, "FAMILY1", f_code="F-001", policy_holder="Alice")
    create(client, "FAMILY2", f_code="f-001", policy_holder="Bob")
    create(client, "NUMBER-F-001", policy_holder="Carol")
    create(client, "NAME", policy_holder="F-001 Name")
    create(client, "PHONE", mobile="F-001")
    create(client, "WILDCARD", f_code=r"F%_\1")
    assert numbers(search(client, "F-001")) == ["FAMILY1", "FAMILY2", "NAME", "NUMBER-F-001", "PHONE"]
    assert numbers(search(client, r"%_\1")) == ["WILDCARD"]
    assert search(client, "' OR true --")["total"] == 0


@pytest.fixture
def statuses(client):
    for number, start, term, ppt, fup, manual in [
        ("101", "01/01/2020", "30", "20", "09/11/2026", None),
        ("102", "01/01/2010", "30", "10", "01/01/2000", None),
        ("103", "01/01/2000", "20", "10", "01/01/2000", None),
        ("104", "01/01/2020", "30", "20", "08/05/2026", None),
        ("105", "01/01/2000", "20", "10", "01/01/2000", "surrender"),
        ("106", "01/01/2000", "20", "10", "01/01/2000", "death_claim"),
    ]:
        create(client, number, commencement_date=start, term=term, ppt=ppt, fup_date=fup)
        if manual:
            assert client.patch(f"{ENDPOINT}/{number}", json={"expected_version": 1, "manual_status": manual}).status_code == 200


@pytest.mark.parametrize("query,expected", [("active", ["101"]), ("PAID UP", ["102"]),
                                         ("fully_paid_up", ["102"]), ("fully-paid-up", ["102"]),
                                         ("maturity", ["103"]), ("lapsed", ["104"]),
                                         ("surrender", ["105"]), ("claim", ["106"]),
                                         ("death_claim", ["106"]), ("death-claim", ["106"])])
def test_business_status_labels_codes_and_partial_queries(client, statuses, query, expected):
    assert numbers(search(client, query)) == expected


def test_status_and_text_matches_are_combined_before_sorting_and_pagination(client):
    for number in ["003", "001", "002"]:
        create(client, number, fup_date="08/05/2026", policy_holder="Z" + number)
    create(client, "004", f_code="LAPSED-FAMILY", fup_date="09/11/2026")
    result = search(client, "lapsed", limit=2, offset=1)
    assert result["total"] == 4 and numbers(result) == ["002", "003"]
    assert numbers(search(client, "lapsed", sort_by="policy_holder", descending=True)) == ["003", "002", "001", "004"]
    assert search(client, "lapsed", offset=100)["items"] == []


def test_search_respects_agency_mode_archive_commission_and_exact_fup_filters(client):
    for number, agency, mode in [("A", "0007", "M"), ("B", "Others", "Y"), ("C", "", "M"), ("D", "0007", "M")]:
        create(client, number, agent_code=agency, mode=mode, fup_date="08/05/2026", f_code="NEEDLE")
    client.delete("/api/v1/policies/D?expected_version=1")
    assert numbers(search(client, "lapsed", agent_code="0007", mode="M", fup_date="08/05/2026")) == ["A"]
    assert numbers(search(client, "NEEDLE", agent_code="0007", include_archived=True)) == ["A", "D"]
    assert numbers(search(client, "lapsed", without_agent_code=True)) == ["C"]
    assert search(client, "lapsed", commission_source="any")["total"] == 0


def test_status_matching_and_serialization_use_one_date_per_request(client, monkeypatch):
    create(client, "A", commencement_date="10/11/2016", term="20", ppt="10", fup_date="09/11/2026")
    calls = []

    def clock():
        calls.append(True)
        return date(2026, 11, 9 if len(calls) == 1 else 10)

    monkeypatch.setattr("app.policy_status.current_date", clock)
    result = search(client, "active")
    assert result["items"][0]["status"] == "active"
    assert result["items"][0]["status_as_of"] == "2026-11-09" and len(calls) == 1


def test_status_search_uses_a_consistent_snapshot_during_an_edit(client, postgres_engine):
    create(client, "A", fup_date="08/05/2026")
    changed = False

    def edit_after_status_scan(connection, cursor, statement, parameters, context, executemany):
        nonlocal changed
        if not changed and statement.startswith("SELECT policies.policy_number, policies.commencement_date"):
            changed = True
            with postgres_engine.begin() as writer:
                writer.execute(text("UPDATE policies SET fup_date = '09/11/2026' WHERE policy_number = 'A'"))

    event.listen(postgres_engine, "after_cursor_execute", edit_after_status_scan)
    try:
        result = search(client, "lapsed")
    finally:
        event.remove(postgres_engine, "after_cursor_execute", edit_after_status_scan)
    assert changed and result["total"] == 1 and result["items"][0]["status"] == "lapsed"
    assert search(client, "lapsed")["total"] == 0


def test_fcode_and_status_searches_are_private_to_the_authenticated_register(client, accounts):
    alice = workspace(client, accounts, "alice")
    for actor, code, fup in [("alice", "PRIVATE", "08/05/2026"), ("bob", "BOB", "09/11/2026")]:
        assert client.post(ENDPOINT, headers=accounts(actor), json={"policy_number": "SAME", "f_code": code, "fup_date": fup}).status_code == 201
    for query in ["PRIVATE", "lapsed"]:
        assert client.get(ENDPOINT, headers=accounts("bob"), params={"search": query}).json()["total"] == 0
        assert client.get(ENDPOINT, headers=accounts("alice"), params={"search": query}).json()["total"] == 1
    assert client.get(ENDPOINT, headers=accounts("bob", alice), params={"search": "lapsed"}).status_code == 403
    assert client.get(ENDPOINT, headers={"Authorization": ""}, params={"search": "active"}).status_code == 401
