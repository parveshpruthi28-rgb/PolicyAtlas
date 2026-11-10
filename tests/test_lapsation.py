from datetime import UTC, date, datetime

import pytest
from sqlalchemy import event, text

from app.lapsation import current_date, target_month
from tests.test_due_list import create
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace

ENDPOINT = "/api/v1/policy-lapsation"
MODES = ENDPOINT + "/payment-modes"


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime(2026, 11, 4, 6, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr("app.lapsation.datetime", FrozenDateTime)


def lapses(client, **params):
    response = client.get(ENDPOINT, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def numbers(result):
    return [row["values"]["policy_number"] for row in result["items"]]


@pytest.mark.parametrize("instant,expected", [
    ("2026-10-31T18:29:00+00:00", date(2026, 10, 31)),
    ("2026-10-31T18:30:00+00:00", date(2026, 11, 1)),
    ("2026-11-03T18:30:00+00:00", date(2026, 11, 4)),
])
def test_current_date_uses_india_calendar(monkeypatch, instant, expected):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime.fromisoformat(instant).astimezone(tz)

    monkeypatch.setattr("app.lapsation.datetime", FrozenDateTime)
    assert current_date() == expected


@pytest.mark.parametrize("today,months,expected", [
    (date(2026, 11, 4), 6, (date(2026, 5, 1), date(2026, 5, 31))),
    (date(2026, 11, 4), 12, (date(2025, 11, 1), date(2025, 11, 30))),
    (date(2026, 11, 4), 60, (date(2021, 11, 1), date(2021, 11, 30))),
    (date(2024, 8, 31), 6, (date(2024, 2, 1), date(2024, 2, 29))),
    (date(2025, 8, 1), 6, (date(2025, 2, 1), date(2025, 2, 28))),
    (date(2026, 1, 1), 6, (date(2025, 7, 1), date(2025, 7, 31))),
])
def test_target_is_complete_month_not_day_offset(today, months, expected):
    assert target_month(months, today) == expected


@pytest.mark.parametrize("months", range(6))
def test_period_helper_rejects_less_than_six_months(months):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        target_month(months, date(2026, 11, 4))
    assert error.value.status_code == 422


@pytest.mark.integration
def test_exact_month_also_requires_lapsed_status(client):
    for number, value in [("MAY1", " 1/5/2026 "), ("MAY3", "03/05/2026"), ("MAY4", "04/05/2026"), ("MAY31", "31/05/2026"),
                          ("AUG1", "2026-08-01"), ("AUG31", "31/08/2026"),
                          ("APRIL", "30/04/2026"), ("JUNE", "01/06/2026"),
                          ("TODAY", "04/11/2026"), ("FUTURE", "30/11/2026"),
                          ("OLD1", "01/11/2021"), ("OLD30", "30/11/2021"),
                          ("INVALID", "31/02/2026"), ("BLANK", "")]:
        create(client, number, value, commencement_date="01/01/2000")
    result = lapses(client)
    assert result["as_of"] == "2026-11-04" and result["months_ago"] == 6
    assert (result["date_from"], result["date_to"]) == ("2026-05-01", "2026-05-31")
    assert (result["target_month_from"], result["target_month_to"]) == ("2026-05-01", "2026-05-31")
    assert result["include_earlier"] is False
    assert numbers(result) == ["MAY1", "MAY3"]
    assert result["unavailable_fup_count"] == 2
    assert result["items"][0]["values"]["fup_date"] == " 1/5/2026 "
    assert all(row["status"] == "lapsed" and row["status_as_of"] == "2026-11-04" for row in result["items"])
    assert numbers(lapses(client, months_ago=60)) == ["OLD1", "OLD30"]
    assert client.get("/api/v1/policies/MAY1").json()["values"]["fup_date"] == " 1/5/2026 "
    assert client.patch("/api/v1/policies/MAY1", json={"expected_version": 1, "values": {"fup_date": "01/11/2026"}}).status_code == 200
    assert numbers(lapses(client)) == ["MAY3"]


@pytest.mark.integration
def test_five_years_and_earlier_includes_target_month_end_and_every_older_year(client):
    for number, value in [("OLDER", "15/01/2010"), ("OCT", "31/10/2021"),
                          ("NOV1", "01/11/2021"), ("NOV30", "30/11/2021"),
                          ("NEWER", "01/12/2021"), ("RECENT", "31/05/2026")]:
        create(client, number, value)
    result = lapses(client, months_ago=60, include_earlier=True)
    assert result["target_month_from"] == "2021-11-01" and result["target_month_to"] == "2021-11-30"
    assert result["date_from"] == "0001-01-01" and result["date_to"] == "2021-11-30"
    assert numbers(result) == ["OLDER", "OCT", "NOV1", "NOV30"]
    assert numbers(lapses(client, months_ago=60)) == ["NOV1", "NOV30"]


@pytest.mark.integration
def test_leap_month_and_calendar_underflow(client, monkeypatch):
    monkeypatch.setattr("app.lapsation.current_date", lambda: date(2024, 9, 1))
    create(client, "LEAP", "29/02/2024")
    create(client, "BAD", "30/02/2024")
    result = lapses(client, months_ago=7)
    assert numbers(result) == ["LEAP"] and result["date_to"] == "2024-02-29"
    monkeypatch.setattr("app.lapsation.current_date", lambda: date(1, 1, 1))
    assert client.get(ENDPOINT, params={"months_ago": 6}).status_code == 422


@pytest.mark.integration
def test_filters_mode_agency_search_commission_and_mode_choices(client):
    for number, fup, values in [
        ("M", "01/05/2026", {"agent_code": "0007", "mode": "M", "policy_holder": "Asha"}),
        ("Y", "02/05/2026", {"agent_code": "0007", "mode": "Y", "policy_holder": "Asha"}),
        ("Q", "03/05/2026", {"agent_code": "B02", "mode": "Q"}),
        ("LEGACY", "03/05/2026", {"agent_code": "0007", "mode": "MLY"}),
        ("NOAGENCY", "02/05/2026", {"agent_code": "", "mode": "OTHER", "mobile": "000123"}),
        ("BAD", "bad", {"agent_code": "0007", "mode": "M"}),
        ("LITERAL", "03/05/2026", {"agent_code": "0007 ", "policy_holder": "100%_literal"}),
    ]:
        create(client, number, fup, **values)
    assert numbers(lapses(client, mode="M", agent_code="0007")) == ["M"]
    assert lapses(client, mode="M", agent_code="0007")["unavailable_fup_count"] == 1
    assert numbers(lapses(client, search="Asha", mode="Y")) == ["Y"]
    assert numbers(lapses(client, search="000123", without_agent_code=True)) == ["NOAGENCY"]
    assert numbers(lapses(client, agent_code="0007 ", search="%_")) == ["LITERAL"]
    assert lapses(client, search="' OR true --")["total"] == 0
    assert lapses(client, commission_source="any")["total"] == 0
    assert client.get(MODES, params={"agent_code": "0007"}).json() == {"items": ["M", "MLY", "Y"]}
    assert client.get(MODES, params={"without_agent_code": True}).json() == {"items": ["OTHER"]}


@pytest.mark.integration
def test_sorting_pagination_archives_and_unknown_modes(client):
    for number, value, name in [("001", "03/05/2026", "Asha"), ("002", "02/05/2026", "Zara"), ("003", "2026-05-02", "Bala")]:
        create(client, number, value, mode=number, policy_holder=name)
    assert numbers(lapses(client)) == ["002", "003", "001"]
    assert numbers(lapses(client, descending=True)) == ["001", "002", "003"]
    assert numbers(lapses(client, sort_by="policy_holder")) == ["001", "003", "002"]
    assert numbers(lapses(client, offset=1, limit=1)) == ["003"]
    assert lapses(client, offset=100)["items"] == []
    assert lapses(client, mode="NOT_SAVED")["total"] == 0
    assert client.delete("/api/v1/policies/002?expected_version=1").status_code == 200
    assert numbers(lapses(client)) == ["003", "001"]
    assert numbers(lapses(client, include_archived=True)) == ["002", "003", "001"]
    assert client.get(MODES).json()["items"] == ["001", "003"]
    assert client.get(MODES, params={"include_archived": True}).json()["items"] == ["001", "002", "003"]


@pytest.mark.integration
def test_lapsation_and_mode_choices_cannot_cross_user_workspaces(client, accounts):
    alice = workspace(client, accounts, "alice")
    for actor, fup, mode in [("alice", "01/05/2026", "M"), ("bob", "30/04/2026", "Q")]:
        assert client.post("/api/v1/policies", headers=accounts(actor), json={
            "policy_number": "SAME", "fup_date": fup, "mode": mode,
        }).status_code == 201
    assert client.get(ENDPOINT, headers=accounts("alice")).json()["total"] == 1
    assert client.get(ENDPOINT, headers=accounts("bob")).json()["total"] == 0
    assert client.get(ENDPOINT, headers=accounts("bob"), params={"months_ago": 7}).json()["total"] == 1
    for path in [ENDPOINT, MODES]:
        assert client.get(path, headers=accounts("bob", alice)).status_code == 403
    assert client.get(MODES, headers=accounts("alice")).json()["items"] == ["M"]
    assert client.get(MODES, headers=accounts("bob")).json()["items"] == ["Q"]


@pytest.mark.integration
@pytest.mark.parametrize("params", [
    *({"months_ago": months} for months in range(6)), {"months_ago": -1}, {"months_ago": 1201}, {"months_ago": "1.5"},
    {"months_ago": "invalid"}, {"include_earlier": "invalid"}, {"limit": 0}, {"limit": 201},
    {"offset": -1}, {"search": "x" * 201}, {"sort_by": "commencement_date"},
    {"commission_source": "invalid"}, {"agent_code": "A", "without_agent_code": True},
])
def test_invalid_periods_and_filters_are_rejected(client, params):
    assert client.get(ENDPOINT, params=params).status_code == 422


@pytest.mark.integration
def test_endpoints_require_authentication_and_empty_results_are_valid(client):
    for path in [ENDPOINT, MODES]:
        assert client.get(path, headers={"Authorization": ""}).status_code == 401
    assert lapses(client, months_ago=1200)["total"] == 0
    assert client.get(ENDPOINT + "/download").status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize("include_earlier", [False, True])
def test_only_lapsed_status_is_counted_and_paginated(client, include_earlier):
    for number, fup, values in [
        ("A-ACTIVE", "04/05/2026", {}),  # Exactly six months is still Active.
        ("B-MATURE", "01/05/2026", {"commencement_date": "01/01/2000", "term": "20", "ppt": "10"}),
        ("C-PAID", "01/05/2026", {"commencement_date": "01/01/2000", "term": "40", "ppt": "10"}),
        ("D-SURRENDER", "01/05/2026", {"manual_status": "surrender"}),
        ("E-DEATH", "01/05/2026", {"manual_status": "death_claim"}),
        ("F-LAPSED", "01/05/2026", {}),
        ("G-LAPSED", "03/05/2026", {}),
        ("H-OLD-PAID", "01/01/2010", {"commencement_date": "01/01/2000", "term": "40", "ppt": "10"}),
    ]:
        create(client, number, fup, **values)
    params = {"include_earlier": include_earlier, "sort_by": "policy_number"}
    result = lapses(client, **params, limit=1, offset=1)
    assert result["total"] == 2 and numbers(result) == ["G-LAPSED"]
    assert result["items"][0]["status"] == "lapsed"
    assert result["items"][0]["status_as_of"] == result["as_of"] == "2026-11-04"
    assert numbers(lapses(client, **params)) == ["F-LAPSED", "G-LAPSED"]
    # Ordinary due-list results still include other statuses in the same FUP month.
    due = client.get("/api/v1/due-list", params={"date_from": "2026-05-01", "date_to": "2026-05-31"}).json()
    assert due["total"] == 7


@pytest.mark.integration
def test_concurrent_status_edit_does_not_mix_statuses_with_lapsed_count(client, postgres_engine):
    create(client, "SNAPSHOT", "01/05/2026")
    edited = False

    def edit_before_page(connection, cursor, statement, parameters, context, executemany):
        nonlocal edited
        if not edited and statement.startswith("SELECT policies.workspace_id"):
            edited = True
            with postgres_engine.begin() as writer:
                writer.execute(text("UPDATE policy_metadata SET manual_status = 'surrender' WHERE policy_number = 'SNAPSHOT'"))

    event.listen(postgres_engine, "before_cursor_execute", edit_before_page)
    try:
        result = lapses(client)
    finally:
        event.remove(postgres_engine, "before_cursor_execute", edit_before_page)
    assert edited and result["total"] == 1
    assert result["items"][0]["status"] == "lapsed"
    assert lapses(client)["total"] == 0
