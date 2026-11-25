import io
from datetime import date

import pdfplumber
import pytest
from sqlalchemy import event, text

from tests.test_due_list import create
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

pytestmark = pytest.mark.integration
PERIOD = {"date_from": "2026-05-01", "date_to": "2026-05-31"}
ENDPOINT = "/api/v1/due-list"


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr("app.policy_status.current_date", lambda: date(2026, 11, 4))


@pytest.fixture
def mixed(client):
    for number, fup, values in [
        ("A-ACTIVE", "04/05/2026", {"total_premium": "10.00"}),
        ("L-LAPSED", "01/05/2026", {"total_premium": "20.00"}),
        ("Y-POLICY", "02/05/2026", {"mode": "Y", "family": "FC002", "total_premium": "5.00"}),
        ("EX-MATURE", "01/05/2026", {"commencement_date": "01/01/2000", "term": "20", "ppt": "10"}),
        ("EX-PAID", "01/05/2026", {"commencement_date": "01/01/2000", "term": "40", "ppt": "10"}),
        ("EX-SURRENDER", "01/05/2026", {"manual_status": "surrender"}),
        ("EX-DEATH", "01/05/2026", {"manual_status": "death_claim"}),
        ("EX-FAMILY", "01/05/2026", {"manual_status": "surrender", "family": "FC004", "mode": "CUSTOM"}),
        ("ARCHIVED", "04/05/2026", {"family": "FC003", "total_premium": "7.00"}),
    ]:
        create(client, number, fup, **{"family": "FC001", "mode": "M", "total_premium": "9000", "agent_code": "A", **values})
    assert client.delete("/api/v1/policies/ARCHIVED?expected_version=1").status_code == 200


def test_due_status_filter_applies_before_totals_sorting_and_pagination(client, mixed):
    params = {**PERIOD, "sort_by": "policy_number"}
    response = client.get(ENDPOINT, params={**params, "offset": 1, "limit": 1})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == 3
    assert [p["values"]["policy_number"] for p in result["items"]] == ["L-LAPSED"]
    records = client.get(ENDPOINT, params=params).json()["items"]
    assert [p["status"] for p in records] == ["active", "lapsed", "lapsed"]
    assert all(p["status_as_of"] == "2026-11-04" for p in records)
    assert client.get("/api/v1/policies").json()["total"] == 8


def test_family_counts_and_premiums_only_use_eligible_rows_in_selected_mode(client, mixed):
    result = client.get(ENDPOINT + "/families", params={**PERIOD, "mode": "M"}).json()
    assert result["total"] == 1 and result["policy_total"] == 2
    group = result["items"][0]
    assert group["fc_code"] == "FC001" and group["policy_count"] == 2
    assert group["total_premium"] == "30.00"
    assert {p["status"] for p in group["policies"]} == {"active", "lapsed"}
    archived = client.get(ENDPOINT + "/families", params={**PERIOD, "mode": "M", "include_archived": True}).json()
    assert archived["total"] == 2 and archived["policy_total"] == 3
    assert all(p["status"] in {"active", "lapsed"} for g in archived["items"] for p in g["policies"])


@pytest.mark.parametrize("view", ["policy", "family"])
def test_pdf_uses_same_eligible_policies_and_payment_mode(client, mixed, view):
    response = client.get(ENDPOINT + "/download", params={**PERIOD, "mode": "M", "view": view, "columns": "policy_number,total_premium,status,mode"})
    assert response.status_code == 200, response.text
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        content = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "A-ACTIVE" in content and "L-LAPSED" in content
    assert "Status" not in content and "Active" not in content and "Lapsed" not in content
    assert "Total policies: 2" in content
    for excluded in ["EX-MATURE", "EX-PAID", "EX-SURRENDER", "EX-DEATH", "EX-FAMILY", "Y-POLICY", "ARCHIVED"]:
        assert excluded not in content
    if view == "family":
        assert "Total families: 1" in content and "30.00" in content
    assert client.get(ENDPOINT + "/download", params={**PERIOD, "mode": "CUSTOM", "view": view}).status_code == 404


def test_saved_mode_choices_are_scoped_deduplicated_and_follow_archive_setting(client, mixed):
    create(client, "MODE-ONLY", "01/05/2026", agent_code="A", mode="ARCH-ONLY")
    assert client.delete("/api/v1/policies/MODE-ONLY?expected_version=1").status_code == 200
    create(client, "OTHER-AGENCY", "01/05/2026", agent_code="B", mode="OTHER")
    create(client, "NO-AGENCY", "", mode="MLY")
    create(client, "BLANK-MODE", "01/05/2026", agent_code="A", mode=" \t")
    modes = ENDPOINT + "/payment-modes"
    assert client.get(modes, params={"agent_code": "A"}).json() == {"items": ["CUSTOM", "M", "Y"]}
    assert client.get(modes, params={"agent_code": "A", "include_archived": True}).json() == {"items": ["ARCH-ONLY", "CUSTOM", "M", "Y"]}
    assert client.get(modes, params={"without_agent_code": True}).json() == {"items": ["MLY"]}
    assert client.get(modes, params={"agent_code": "A", "without_agent_code": True}).status_code == 422
    assert client.get(modes, headers={"Authorization": ""}).status_code == 401


def test_due_payment_modes_cannot_cross_workspaces(client, accounts):
    alice = workspace(client, accounts, "alice")
    for actor, mode in [("alice", "M"), ("bob", "Q")]:
        assert client.post("/api/v1/policies", headers=accounts(actor), json={"policy_number": "SAME", "mode": mode}).status_code == 201
    for actor, mode in [("alice", "M"), ("bob", "Q")]:
        assert client.get(ENDPOINT + "/payment-modes", headers=accounts(actor)).json() == {"items": [mode]}
    assert client.get(ENDPOINT + "/payment-modes", headers=accounts("bob", alice)).status_code == 403


@pytest.mark.parametrize("path", ["", "/families", "/download"])
def test_status_scan_and_returned_rows_share_snapshot_during_edit(client, postgres_engine, path):
    create(client, "SNAPSHOT", "04/05/2026")
    edited = False

    def edit_after_scan(connection, cursor, statement, parameters, context, executemany):
        nonlocal edited
        if not edited and statement.startswith("SELECT policies.policy_number, policies.fup_date"):
            edited = True
            with postgres_engine.begin() as writer:
                writer.execute(text("UPDATE policy_metadata SET manual_status = 'surrender' WHERE policy_number = 'SNAPSHOT'"))

    event.listen(postgres_engine, "after_cursor_execute", edit_after_scan)
    try:
        response = client.get(ENDPOINT + path, params={**PERIOD, "columns": "policy_number,status"})
    finally:
        event.remove(postgres_engine, "after_cursor_execute", edit_after_scan)
    assert edited and response.status_code == 200, response.text
    if path == "/download":
        with pdfplumber.open(io.BytesIO(response.content)) as pdf:
            assert "SNAPSHOT" in "\n".join(page.extract_text() or "" for page in pdf.pages)
    else:
        result = response.json()
        assert result["total"] == 1
        policy = result["items"][0]["policies"][0] if path else result["items"][0]
        assert policy["status"] == "active" and policy["status_as_of"] == "2026-11-04"
    assert client.get(ENDPOINT, params=PERIOD).json()["total"] == 0
