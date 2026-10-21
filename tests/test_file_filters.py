import pytest

from tests.test_api import upload

pytestmark = pytest.mark.integration


def test_file_search_and_status_filter_match_total_before_pagination(client):
    upload(client, name="October_2026.pdf")
    upload(client, name="October duplicate.pdf")
    upload(client, name="October_bad.pdf", content=b"not a pdf")
    upload(client, name="November.pdf", content=b"also not a pdf")

    response = client.get("/api/v1/uploaded-files", params={"search": "OCTOBER", "limit": 1})
    assert response.status_code == 200
    assert response.json()["total"] == 3
    assert len(response.json()["items"]) == 1
    response = client.get(
        "/api/v1/uploaded-files", params={"search": "October", "status": "failed"}
    )
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["original_filename"] == "October_bad.pdf"
    # Search characters are literal, not SQL LIKE wildcards.
    assert client.get("/api/v1/uploaded-files", params={"search": "_"}).json()["total"] == 2
    assert client.get("/api/v1/uploaded-files", params={"search": "%"}).json()["total"] == 0
    assert client.get("/api/v1/uploaded-files?status=unknown").status_code == 422
