from datetime import date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Membership
from app.policy_status import calculate_status, current_date
from tests.pdf_factory import example, make_pdf
from tests.test_families import create
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

TODAY = date(2026, 11, 9)


def status(**values):
    return calculate_status(values, today=TODAY)["status"]


@pytest.mark.parametrize("values,expected", [
    ({"commencement_date": "09/11/2006", "term": "20", "ppt": "10", "fup_date": "01/01/2000"}, "maturity"),
    ({"commencement_date": "09/11/2016", "term": "20", "ppt": "10", "fup_date": "01/01/2000"}, "fully_paid_up"),
    ({"commencement_date": "10/11/2016", "term": "20", "ppt": "10", "fup_date": "08/05/2026"}, "lapsed"),
    ({"commencement_date": "10/11/2016", "term": "20", "ppt": "10", "fup_date": "09/05/2026"}, "active"),
    ({"fup_date": "10/05/2026"}, "active"),
    ({"fup_date": "2026-05-08"}, "lapsed"),
    ({"commencement_date": "2020-11-09", "term": "20", "ppt": "10", "fup_date": "09/11/2030"}, "active"),
    ({"commencement_date": "09/11/2016", "term": "10", "ppt": "10"}, "maturity"),
    ({"commencement_date": "09/11/2016", "term": "20", "ppt": "25"}, "active"),
    ({"commencement_date": "09/11/2016", "ppt": "10"}, "active"),
    ({"commencement_date": "31/02/2016", "term": "10", "ppt": "5", "fup_date": "01/01/2020"}, "lapsed"),
    ({"commencement_date": "09/11/2016", "term": "invalid", "ppt": "10"}, "active"),
    ({"commencement_date": "09/11/2016", "term": "0", "ppt": "-5"}, "active"),
    ({"commencement_date": "09/11/9990", "term": "9999", "ppt": "9999"}, "active"),
    ({"fup_date": "not a date"}, "active"), ({}, "active"),
])
def test_calculated_rules_and_priority(values, expected):
    original = values.copy()
    assert status(**values) == expected
    assert values == original


@pytest.mark.parametrize("manual", ["surrender", "death_claim"])
def test_manual_status_wins_over_every_date_rule(manual):
    result = calculate_status({"commencement_date": "01/01/2000", "term": "5", "ppt": "2", "fup_date": "01/01/2000"}, manual, today=TODAY)
    assert result["status"] == manual and result["status_as_of"] == "2026-11-09"


def test_calendar_month_and_leap_year_boundaries():
    assert calculate_status({"fup_date": "27/02/2025"}, today=date(2025, 8, 31))["status"] == "lapsed"
    assert calculate_status({"fup_date": "28/02/2025"}, today=date(2025, 8, 31))["status"] == "active"
    assert calculate_status({"fup_date": "28/02/2024"}, today=date(2024, 8, 31))["status"] == "lapsed"
    assert calculate_status({"fup_date": "29/02/2024"}, today=date(2024, 8, 31))["status"] == "active"
    values = {"commencement_date": "29/02/2004", "term": "21", "ppt": "10"}
    assert calculate_status(values, today=date(2025, 2, 27))["status"] == "fully_paid_up"
    assert calculate_status(values, today=date(2025, 2, 28))["status"] == "maturity"
    assert calculate_status({"fup_date": "01/01/0001"}, today=date(1, 1, 1))["status"] == "active"


def test_status_clock_uses_india_timezone(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert str(tz) == "Asia/Kolkata"
            return cls(2026, 11, 10, 0, 1, tzinfo=tz)

    monkeypatch.setattr("app.policy_status.datetime", Clock)
    assert current_date() == date(2026, 11, 10)


@pytest.mark.integration
def test_status_is_computed_on_every_read_and_shared_by_register_and_family_views(client, monkeypatch):
    monkeypatch.setattr("app.policy_status.current_date", lambda: TODAY)
    create(client, "A", f_code="F1", commencement_date="10/11/2016", term="20", ppt="10", fup_date="09/11/2026")
    assert client.get("/api/v1/policies/A").json()["status"] == "active"
    period = {"date_from": "2026-11-01", "date_to": "2026-11-30"}
    assert client.get("/api/v1/due-list/families", params=period).json()["policy_total"] == 1
    monkeypatch.setattr("app.policy_status.current_date", lambda: date(2026, 11, 10))
    for path in ["/api/v1/policies/A", "/api/v1/policies", "/api/v1/families"]:
        result = client.get(path).json()
        record = result if "values" in result else result["items"][0]
        if "policies" in record:
            record = record["policies"][0]
        assert record["status"] == "fully_paid_up" and record["metadata"]["version"] == 1
    assert client.get("/api/v1/due-list/families", params=period).json()["policy_total"] == 0
    assert len(client.get("/api/v1/policies/A/history").json()["items"]) == 1


@pytest.mark.integration
def test_active_count_uses_business_status_before_pagination_and_excludes_archives(client, monkeypatch):
    monkeypatch.setattr("app.policy_status.current_date", lambda: TODAY)
    for number, values in [
        ("A-LAPSED", {"fup_date": "01/01/2020"}),
        ("B-MATURE", {"commencement_date": "01/01/2000", "term": "20", "ppt": "10"}),
        ("C-PAID", {"commencement_date": "01/01/2000", "term": "40", "ppt": "10"}),
        ("D-SURRENDER", {"manual_status": "surrender"}),
        ("E-DEATH", {"manual_status": "death_claim"}),
        ("F-ACTIVE", {"fup_date": "09/11/2026"}),
        ("G-OTHER", {"agent_code": "B"}),
        ("H-ARCHIVED", {}),
        ("I-BLANK", {"agent_code": "", "fup_date": ""}),
    ]:
        create(client, number, **{"agent_code": "A", "fup_date": "09/11/2026", **values})
    assert client.delete("/api/v1/policies/H-ARCHIVED?expected_version=1").status_code == 200
    for filters, total, active, due in [
        ({}, 8, 3, 2), ({"include_archived": True}, 9, 3, 2),
        ({"offset": 5}, 8, 3, 2), ({"agent_code": "A"}, 6, 1, 1),
        ({"agent_code": "B"}, 1, 1, 1), ({"without_agent_code": True}, 1, 1, 0),
        ({"search": "A-LAPSED"}, 1, 0, 0),
    ]:
        result = client.get("/api/v1/policies", params={"count_active": True, "limit": 1, **filters})
        assert result.status_code == 200, result.text
        assert result.json()["total"] == total and result.json()["active_total"] == active
        assert result.json()["due_this_month"] == due
        assert len(result.json()["items"]) == 1
    assert "active_total" not in client.get("/api/v1/policies").json()
    assert client.patch("/api/v1/policies/F-ACTIVE", json={"expected_version": 1, "manual_status": "surrender"}).status_code == 200
    assert client.get("/api/v1/policies?count_active=true").json()["active_total"] == 2
    assert client.get("/api/v1/policies?count_active=true").json()["due_this_month"] == 1


@pytest.mark.integration
def test_due_month_count_matches_due_list_at_month_and_leap_year_boundaries(client, monkeypatch):
    monkeypatch.setattr("app.policy_status.current_date", lambda: date(2024, 2, 29))
    for number, fup in [
        ("START", " 1/2/2024 "), ("END", "2024-02-29"),
        ("BEFORE", "31/01/2024"), ("AFTER", "01/03/2024"),
        ("INVALID", "30/02/2024"), ("BLANK", ""),
    ]:
        create(client, number, fup_date=fup)
    summary = client.get("/api/v1/policies?count_active=true&limit=1").json()
    due = client.get("/api/v1/due-list?date_from=2024-02-01&date_to=2024-02-29").json()
    assert summary["due_this_month"] == due["total"] == 2


@pytest.mark.integration
def test_manual_status_updates_are_atomic_versioned_audited_and_clearable(client, monkeypatch):
    monkeypatch.setattr("app.policy_status.current_date", lambda: TODAY)
    original = create(client, "A", commencement_date="01/01/2000", term="20", ppt="10")
    result = client.patch("/api/v1/policies/A", json={"expected_version": 1, "manual_status": "surrender"})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "surrender" and result.json()["values"] == original["values"]
    assert result.json()["metadata"]["version"] == 2
    stale = client.patch("/api/v1/policies/A", json={"expected_version": 1, "values": {"mobile": "SHOULD NOT SAVE"}, "manual_status": "death_claim"})
    assert stale.status_code == 409
    result = client.patch("/api/v1/policies/A", json={"expected_version": 2, "values": {"mobile": "00123"}, "manual_status": "death_claim"})
    assert result.status_code == 200 and result.json()["status"] == "death_claim"
    history = client.get("/api/v1/policies/A/history").json()["items"]
    assert history[0]["before"]["manual_status"] == "surrender"
    assert history[0]["after"]["manual_status"] == "death_claim"
    assert history[1]["action"] == "update_status" and history[1]["changed_by"] == "local-developer"
    # Repeating the already-saved setting does not bump versions or audit again.
    same = client.patch("/api/v1/policies/A", json={"expected_version": 3, "manual_status": "death_claim"})
    assert same.json()["metadata"]["version"] == 3
    result = client.patch("/api/v1/policies/A", json={"expected_version": 3, "manual_status": None})
    assert result.json()["status"] == "maturity" and result.json()["metadata"]["manual_status"] is None


@pytest.mark.integration
def test_manual_status_survives_imports_archives_and_restore(client):
    original = example("000000001", f_code="F1")
    created = client.post("/api/v1/policies", json={**original, "manual_status": "death_claim"})
    assert created.status_code == 201 and created.json()["status"] == "death_claim"
    result = client.post("/api/v1/imports", files=[("files", ("update.pdf", make_pdf([{**original, "mobile": "000999"}]), "application/pdf"))])
    import_id = result.json()["files"][0]["import_id"]
    row = client.get(f"/api/v1/imports/{import_id}").json()["rows"][0]
    assert client.post(f"/api/v1/imports/{import_id}/commit", json={"decisions": [{"row_id": row["row_id"], "action": "apply", "expected_version": 1}]}).status_code == 200
    record = client.get("/api/v1/policies/000000001").json()
    assert record["status"] == "death_claim" and record["values"]["mobile"] == "000999"
    version = record["metadata"]["version"]
    assert client.delete(f"/api/v1/policies/000000001?expected_version={version}").json()["status"] == "death_claim"
    assert client.post("/api/v1/policies/000000001/restore", json={"expected_version": version + 1}).json()["status"] == "death_claim"


@pytest.mark.integration
def test_status_changes_cannot_cross_workspaces_or_viewer_permissions(client, accounts, postgres_engine):
    for actor in ["alice", "bob"]:
        workspace(client, accounts, actor)
        assert client.post("/api/v1/policies", headers=accounts(actor), json={"policy_number": "SAME"}).status_code == 201
    assert client.patch("/api/v1/policies/SAME", headers=accounts("alice"), json={"expected_version": 1, "manual_status": "surrender"}).status_code == 200
    assert client.get("/api/v1/policies/SAME", headers=accounts("bob")).json()["metadata"]["manual_status"] is None
    assert client.get("/api/v1/policies?count_active=true", headers=accounts("alice")).json()["active_total"] == 0
    assert client.get("/api/v1/policies?count_active=true", headers=accounts("bob")).json()["active_total"] == 1
    alice = workspace(client, accounts, "alice")
    assert client.patch("/api/v1/policies/SAME", headers=accounts("bob", alice), json={"expected_version": 2, "manual_status": "death_claim"}).status_code == 403
    with Session(postgres_engine) as session:
        session.scalar(select(Membership).where(Membership.workspace_id == alice, Membership.user_id == "alice")).role = "viewer"
        session.commit()
    assert client.patch("/api/v1/policies/SAME", headers=accounts("alice"), json={"expected_version": 2, "manual_status": "death_claim"}).status_code == 403


@pytest.mark.integration
@pytest.mark.parametrize("body", [{"manual_status": "active"}, {"manual_status": "lapsed"}, {"manual_status": "unknown"}, {}, {"values": {}}, {"values": {"manual_status": "death_claim"}}])
def test_only_manual_terminal_statuses_are_writable(client, body):
    create(client, "A")
    assert client.patch("/api/v1/policies/A", json={"expected_version": 1, **body}).status_code == 422
    assert client.get("/api/v1/policies/A").json()["metadata"]["version"] == 1
