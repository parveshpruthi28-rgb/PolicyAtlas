from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.due_list import current_month, due_range, maximum_end_date, parse_policy_date
from app.models import PolicyMetadata

ENDPOINT = "/api/v1/due-list"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("03/04/2026", date(2026, 4, 3)),
        (" 1/2/2024 ", date(2024, 2, 1)),
        ("2024-02-29", date(2024, 2, 29)),
        ("29/02/2024", date(2024, 2, 29)),
        ("29/02/2026", None),
        ("31/04/2026", None),
        ("2026-02-31", None),
        ("00/00/0000", None),
        ("", None),
        ("N/A", None),
        ("20260101", None),
        ("01/02/26", None),
        ("2026-10-01T00:00:00Z", None),
    ],
)
def test_fup_dates_are_interpreted_without_rolling_invalid_dates_forward(text, expected):
    assert parse_policy_date(text) == expected


@pytest.mark.parametrize(
    "instant, expected",
    [
        ("2026-10-31T18:29:00+00:00", (date(2026, 10, 1), date(2026, 10, 31))),
        ("2026-10-31T18:30:00+00:00", (date(2026, 11, 1), date(2026, 11, 30))),
        ("2026-12-31T19:00:00+00:00", (date(2027, 1, 1), date(2027, 1, 31))),
        ("2024-02-15T00:00:00+00:00", (date(2024, 2, 1), date(2024, 2, 29))),
    ],
)
def test_default_month_uses_indian_time_and_real_calendar_boundaries(
    monkeypatch, instant, expected
):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime.fromisoformat(instant).astimezone(tz)

    monkeypatch.setattr("app.due_list.datetime", FrozenDateTime)
    assert current_month() == expected
    assert due_range(None, None) == expected


def test_three_calendar_month_limit_is_inclusive_and_bounded_at_end_of_month():
    assert maximum_end_date(date(2026, 1, 1)) == date(2026, 3, 31)
    assert maximum_end_date(date(2026, 10, 31)) == date(2027, 1, 30)
    assert maximum_end_date(date(9999, 10, 1)) == date.max
    assert due_range(date(2026, 1, 1), date(2026, 3, 31)) == (date(2026, 1, 1), date(2026, 3, 31))
    for start, end in [
        (date(2026, 1, 1), None),
        (None, date(2026, 1, 1)),
        (date(2026, 2, 1), date(2026, 1, 31)),
        (date(2026, 1, 1), date(2026, 4, 1)),
    ]:
        with pytest.raises(HTTPException) as error:
            due_range(start, end)
        assert error.value.status_code == 422


def create(client, number, fup, **values):
    response = client.post(
        "/api/v1/policies",
        json={
            "policy_number": number,
            "fup_date": fup,
            **values,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def due(client, **params):
    response = client.get(
        ENDPOINT, params={"date_from": "2026-10-01", "date_to": "2026-10-31", **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


def numbers(result):
    return [policy["values"]["policy_number"] for policy in result["items"]]


@pytest.mark.integration
def test_inclusive_fup_filter_preserves_text_skips_invalid_dates_and_excludes_archives(client):
    for number, value in [
        ("001", " 01/10/2026 "),
        ("002", "31/10/2026"),
        ("003", "2026-10-15"),
        ("004", "30/09/2026"),
        ("005", "01/11/2026"),
        ("006", ""),
        ("007", "31/02/2026"),
        ("008", "N/A"),
        ("009", "15/10/2025"),
        ("010", "01/10/2026"),
    ]:
        create(client, number, value)
    assert client.delete("/api/v1/policies/010?expected_version=1").status_code == 200
    result = due(client)
    assert numbers(result) == ["001", "003", "002"]
    assert result["total"] == 3
    assert result["unavailable_fup_count"] == 3
    assert result["items"][0]["values"]["fup_date"] == " 01/10/2026 "
    assert result["date_from"] == "2026-10-01" and result["date_to"] == "2026-10-31"
    assert numbers(due(client, include_archived=True)) == ["001", "010", "003", "002"]
    assert client.get("/api/v1/policies/001").json()["values"]["fup_date"] == " 01/10/2026 "


@pytest.mark.integration
def test_chronological_sort_crosses_years_and_pagination_has_stable_ties(client):
    for number, value in [
        ("001", "01/01/2027"),
        ("002", "31/12/2026"),
        ("003", "31/12/2026"),
        ("004", "01/02/2027"),
    ]:
        create(client, number, value, policy_holder="Name " + number)
    params = {"date_from": "2026-12-01", "date_to": "2027-02-28"}
    assert numbers(due(client, **params)) == ["002", "003", "001", "004"]
    assert numbers(due(client, **params, descending=True)) == ["004", "001", "002", "003"]
    pages = [due(client, **params, offset=index, limit=1) for index in range(4)]
    assert all(page["total"] == 4 for page in pages)
    assert [numbers(page)[0] for page in pages] == ["002", "003", "001", "004"]
    assert numbers(due(client, **params, sort_by="policy_holder", descending=True)) == [
        "004",
        "003",
        "002",
        "001",
    ]
    assert numbers(due(client, **params, sort_by="policy_number")) == ["001", "002", "003", "004"]
    assert due(client, **params, offset=100)["items"] == []


@pytest.mark.integration
def test_due_list_scopes_agency_search_payment_mode_commission_and_invalid_count(
    client, postgres_engine
):
    create(client, "001", "03/10/2026", agent_code="0007", policy_holder="Asha", mode="YLY")
    create(client, "002", "04/10/2026", agent_code="B02", policy_holder="Asha", mode="YLY")
    create(client, "003", "05/10/2026", agent_code="", mobile="001234", mode="MLY")
    create(client, "004", "", agent_code="0007")
    create(client, "005", "bad", agent_code="B02")
    create(client, "006", "06/10/2026", agent_code="0007 ", policy_holder="100%_literal")
    with Session(postgres_engine) as session:
        session.get(PolicyMetadata, ("00000000-0000-0000-0000-000000000001", "001")).created_from_commission_bill = "yes"
        session.get(PolicyMetadata, ("00000000-0000-0000-0000-000000000001", "002")).updated_from_commission_bill = "yes"
        session.commit()
    result = due(client, agent_code="0007")
    assert numbers(result) == ["001"]
    assert result["unavailable_fup_count"] == 1
    assert numbers(due(client, agent_code="0007 ", search="%_")) == ["006"]
    assert due(client, search="' OR true --")["total"] == 0
    assert numbers(due(client, without_agent_code=True, search="001234")) == ["003"]
    assert numbers(due(client, mode="YLY", search="Asha", commission_source="any")) == [
        "001",
        "002",
    ]
    assert numbers(due(client, commission_source="created")) == ["001"]
    assert numbers(due(client, commission_source="updated")) == ["002"]
    assert due(client, agent_code="missing")["items"] == []


@pytest.mark.integration
def test_default_endpoint_and_changes_to_fup_are_reflected(client, monkeypatch):
    monkeypatch.setattr(
        "app.due_list.current_month", lambda: (date(2026, 10, 1), date(2026, 10, 31))
    )
    create(client, "001", "31/10/2026")
    assert numbers(client.get(ENDPOINT).json()) == ["001"]
    assert (
        client.patch(
            "/api/v1/policies/001",
            json={
                "expected_version": 1,
                "values": {"fup_date": "01/11/2026"},
            },
        ).status_code
        == 200
    )
    assert due(client)["total"] == 0
    assert numbers(due(client, date_from="2026-11-01", date_to="2026-11-30")) == ["001"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "2026-01-01"},
        {"date_to": "2026-01-31"},
        {"date_from": "2026-02-01", "date_to": "2026-01-31"},
        {"date_from": "2026-01-01", "date_to": "2026-04-01"},
        {"date_from": "2026-02-30", "date_to": "2026-03-01"},
        {"limit": 201},
        {"limit": 0},
        {"offset": -1},
        {"search": "x" * 201},
        {"sort_by": "address"},
        {"commission_source": "invalid"},
        {"agent_code": "0007", "without_agent_code": True},
        {"agent_code": "x" * 10001},
    ],
)
def test_due_endpoint_rejects_invalid_ranges_and_parameters(client, params):
    assert client.get(ENDPOINT, params=params).status_code == 422


@pytest.mark.integration
def test_due_endpoint_requires_authentication(client):
    assert client.get(ENDPOINT, headers={"Authorization": ""}).status_code == 401
