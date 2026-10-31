from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session

from app.models import PolicyMetadata
from app.new_business import current_year

ENDPOINT = "/api/v1/new-business"


def create(client, number, commencement, **values):
    response = client.post(
        "/api/v1/policies",
        json={
            "policy_number": number,
            "commencement_date": commencement,
            "fup_date": "01/01/1999",
            **values,
        },
    )
    assert response.status_code == 201, response.text


def business(client, **params):
    response = client.get(ENDPOINT, params={"year": 2026, **params})
    assert response.status_code == 200, response.text
    return response.json()


def numbers(result):
    return [item["values"]["policy_number"] for item in result["items"]]


@pytest.mark.parametrize(
    "instant, expected",
    [
        ("2026-03-31T18:29:00+00:00", 2025),
        ("2026-03-31T18:30:00+00:00", 2026),
        ("2026-12-31T18:30:00+00:00", 2026),
        ("2026-01-01T00:00:00+00:00", 2025),
    ],
)
def test_current_financial_year_uses_indian_time(monkeypatch, instant, expected):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime.fromisoformat(instant).astimezone(tz)

    monkeypatch.setattr("app.new_business.datetime", FrozenDateTime)
    assert current_year() == expected


@pytest.mark.integration
def test_full_year_uses_commencement_not_fup_or_creation_date(client, monkeypatch):
    monkeypatch.setattr("app.new_business.current_year", lambda: 2026)
    for number, value in [
        ("001", " 1/4/2026 "),
        ("002", "31/03/2027"),
        ("003", "2026-06-15"),
        ("004", "31/03/2026"),
        ("005", "01/04/2027"),
        ("006", ""),
        ("007", "29/02/2026"),
        ("008", "N/A"),
        ("009", "29/02/2024"),
    ]:
        create(client, number, value)
    result = client.get(ENDPOINT).json()
    assert result["year"] == 2026
    assert (result["date_from"], result["date_to"]) == ("2026-04-01", "2027-03-31")
    assert numbers(result) == ["001", "003", "002"]
    assert result["total"] == 3
    assert result["unavailable_commencement_count"] == 3
    assert result["items"][0]["values"]["commencement_date"] == " 1/4/2026 "
    assert numbers(business(client, year=2023)) == ["009"]
    assert numbers(business(client, year=2025)) == ["004"]
    assert numbers(business(client, year=2027)) == ["005"]
    assert (
        client.patch(
            "/api/v1/policies/001",
            json={"expected_version": 1, "values": {"commencement_date": "01/01/2025"}},
        ).status_code
        == 200
    )
    assert numbers(business(client)) == ["003", "002"]


@pytest.mark.integration
def test_chronological_sort_pagination_and_archives(client):
    for number, value in [("001", "01/12/2026"), ("002", "02/05/2026"), ("003", "02/05/2026")]:
        create(client, number, value, policy_holder="Name " + number)
    assert numbers(business(client)) == ["002", "003", "001"]
    assert numbers(business(client, descending=True)) == ["001", "002", "003"]
    pages = [business(client, offset=index, limit=1) for index in range(3)]
    assert all(page["total"] == 3 for page in pages)
    assert [numbers(page)[0] for page in pages] == ["002", "003", "001"]
    assert numbers(business(client, sort_by="policy_holder", descending=True)) == [
        "003",
        "002",
        "001",
    ]
    assert numbers(business(client, sort_by="policy_number")) == ["001", "002", "003"]
    assert business(client, offset=100)["items"] == []
    assert client.delete("/api/v1/policies/002?expected_version=1").status_code == 200
    assert numbers(business(client)) == ["003", "001"]
    assert numbers(business(client, include_archived=True)) == ["002", "003", "001"]


@pytest.mark.integration
def test_agency_search_mode_commission_and_unavailable_count(client, postgres_engine):
    create(client, "001", "01/05/2026", agent_code="0007", policy_holder="Asha", mode="YLY")
    create(client, "002", "02/05/2026", agent_code="B02", policy_holder="Asha", mode="YLY")
    create(client, "003", "03/05/2026", agent_code="", mobile="001234", mode="MLY")
    create(client, "004", "", agent_code="0007")
    create(client, "005", "bad", agent_code="B02")
    create(client, "006", "04/05/2026", agent_code="0007 ", policy_holder="100%_literal")
    with Session(postgres_engine) as session:
        session.get(PolicyMetadata, ("00000000-0000-0000-0000-000000000001", "001")).created_from_commission_bill = "yes"
        session.get(PolicyMetadata, ("00000000-0000-0000-0000-000000000001", "002")).updated_from_commission_bill = "yes"
        session.commit()
    result = business(client, agent_code="0007")
    assert numbers(result) == ["001"]
    assert result["unavailable_commencement_count"] == 1
    assert numbers(business(client, agent_code="0007 ", search="%_")) == ["006"]
    assert business(client, search="' OR true --")["total"] == 0
    assert numbers(business(client, without_agent_code=True, search="001234")) == ["003"]
    assert numbers(business(client, mode="YLY", search="Asha", commission_source="any")) == [
        "001",
        "002",
    ]
    assert numbers(business(client, commission_source="created")) == ["001"]
    assert numbers(business(client, commission_source="updated")) == ["002"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "params",
    [
        {"year": 0},
        {"year": 9999},
        {"year": 10000},
        {"year": "2026.5"},
        {"year": "invalid"},
        {"limit": 201},
        {"limit": 0},
        {"offset": -1},
        {"search": "x" * 201},
        {"sort_by": "fup_date"},
        {"commission_source": "invalid"},
        {"agent_code": "0007", "without_agent_code": True},
        {"agent_code": "x" * 10001},
    ],
)
def test_validates_year_and_filters(client, params):
    assert client.get(ENDPOINT, params=params).status_code == 422


@pytest.mark.integration
def test_authentication_required_and_no_download_endpoint(client):
    assert client.get(ENDPOINT, headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.get(ENDPOINT + "/download").status_code == 404
    assert business(client, year=1)["total"] == 0
    assert business(client, year=9998)["total"] == 0
