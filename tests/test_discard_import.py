from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Import, ImportRow, PolicyChange
from tests.commission_factory import commission_row, make_commission_pdf
from tests.pdf_factory import example, make_pdf
from tests.test_api import upload
from tests.test_commission_api import commission_upload

pytestmark = pytest.mark.integration


def discard(client, file):
    return client.post(f"/api/v1/imports/{file['import_id']}/discard")


@pytest.mark.parametrize("kind", ["nb_statement", "commission_bill"])
def test_discard_whole_import_retains_policies_pdf_rows_and_history(client, postgres_engine, kind):
    create = client.post("/api/v1/policies", json=example())
    assert create.status_code == 201
    if kind == "commission_bill":
        data = make_commission_pdf([commission_row(), commission_row("000000002")])
        file = commission_upload(client, data=data)
    else:
        data = make_pdf([example(policy_holder="CHANGED PERSON"), example("000000002")])
        file = upload(client, content=data)
    before = client.get("/api/v1/policies?include_archived=true").json()
    with Session(postgres_engine) as session:
        history_count = session.scalar(select(func.count()).select_from(PolicyChange))
    result = discard(client, file)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "discarded" and result.json()["skipped"] == 2
    assert discard(client, file).json() == result.json()  # Retry is idempotent.
    assert client.get("/api/v1/policies?include_archived=true").json() == before
    assert client.get(f"/api/v1/uploaded-files/{file['id']}/download").content == data
    view = client.get(f"/api/v1/imports/{file['import_id']}").json()
    assert view["status"] == view["uploaded_file"]["status"] == "discarded"
    assert view["discard_result"] == result.json()
    assert view["total_rows"] == len(view["rows"]) == 2
    assert client.post(f"/api/v1/imports/{file['import_id']}/commit", json={}).status_code == 409
    listed = client.get("/api/v1/uploaded-files?status=discarded").json()
    assert listed["total"] == 1 and listed["items"][0]["import_status"] == "discarded"
    with Session(postgres_engine) as session:
        draft = session.get(Import, file["import_id"])
        assert draft.summary["discarded_by"] == "local-developer"
        assert draft.committed_at is None
        assert session.scalar(select(func.count()).select_from(PolicyChange)) == history_count
        assert session.scalar(select(func.count()).select_from(ImportRow)) == 2


def test_discard_removes_pending_conflicts_and_reupload_starts_a_new_review(client):
    older = upload(client, [example(policy_holder="OLDER NAME")])
    newer = upload(client, [example(policy_holder="NEWER NAME")])
    endpoint = f"/api/v1/imports/{newer['import_id']}"
    assert client.get(endpoint).json()["rows"][0]["conflicting_import_ids"] == [older["import_id"]]
    assert discard(client, older).status_code == 200
    row = client.get(endpoint).json()["rows"][0]
    assert row["proposed_action"] == "new" and row["conflicting_import_ids"] == []
    assert client.post(endpoint + "/commit", json={}).json()["inserted"] == 1
    fresh = upload(client, [example(policy_holder="OLDER NAME")])
    assert fresh["status"] == "processed" and fresh["import_id"] != older["import_id"]
    assert fresh["duplicate_of_id"] == older["id"]
    assert fresh["import_status"] == "preview"
    assert client.get(f"/api/v1/imports/{older['import_id']}").json()["status"] == "discarded"
    assert client.get("/api/v1/policies/000000001").json()["values"]["policy_holder"] == "NEWER NAME"


def test_duplicate_uploads_link_to_discarded_history_but_new_upload_is_reviewable(client):
    data = make_pdf([example()])
    first = upload(client, content=data)
    duplicate = upload(client, content=data)
    assert duplicate["import_id"] == first["import_id"]
    assert discard(client, duplicate).status_code == 200
    items = {item["id"]: item for item in client.get("/api/v1/uploaded-files").json()["items"]}
    assert items[duplicate["id"]]["status"] == "duplicate"
    assert items[duplicate["id"]]["import_status"] == "discarded"
    fresh = upload(client, content=data)
    assert fresh["status"] == "processed" and fresh["import_id"] != first["import_id"]
    assert client.get(f"/api/v1/imports/{fresh['import_id']}").json()["counts"] == {"new": 1}
    assert client.post(f"/api/v1/imports/{fresh['import_id']}/commit", json={}).json()["inserted"] == 1


def test_all_rows_are_discarded_beyond_preview_page_limit(client):
    file = commission_upload(client, [commission_row(f"{index:09d}") for index in range(1, 502)])
    assert file["status"] == "processed"
    result = discard(client, file)
    assert result.status_code == 200 and result.json()["skipped"] == 501
    view = client.get(f"/api/v1/imports/{file['import_id']}?offset=500&limit=1").json()
    assert view["status"] == "discarded" and len(view["rows"]) == 1
    assert client.get("/api/v1/policies").json()["total"] == 0


def test_saved_import_cannot_be_discarded_and_authentication_is_required(client):
    file = upload(client)
    endpoint = f"/api/v1/imports/{file['import_id']}"
    for token in ["", "Bearer wrong"]:
        assert client.post(endpoint + "/discard", headers={"Authorization": token}).status_code == 401
    assert client.get(endpoint).json()["status"] == "preview"
    assert client.post(endpoint + "/commit", json={}).status_code == 200
    assert discard(client, file).status_code == 409
    assert client.get("/api/v1/policies").json()["total"] == 1
    assert client.post("/api/v1/imports/missing/discard").status_code == 404


def test_discard_racing_commit_has_a_single_whole_import_outcome(client):
    file = upload(client, [example(), example("000000002")])
    endpoint = f"/api/v1/imports/{file['import_id']}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = pool.submit(client.post, endpoint + "/commit", json={})
        discarded = pool.submit(discard, client, file)
        saved, discarded = saved.result(), discarded.result()
    assert sorted([saved.status_code, discarded.status_code]) == [200, 409]
    state = client.get(endpoint).json()["status"]
    assert client.get("/api/v1/policies").json()["total"] == (2 if state == "committed" else 0)
    assert state == ("committed" if saved.status_code == 200 else "discarded")
