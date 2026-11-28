import pytest

from tests.commission_factory import commission_row, make_commission_pdf
from tests.pdf_factory import example, make_pdf

pytestmark = pytest.mark.integration


@pytest.fixture(params=["nb_statement", "commission_bill"])
def source(request):
    if request.param == "commission_bill":
        data = make_commission_pdf([
            commission_row(number="000000001"), commission_row(number="000000002"),
        ])
        return "/api/v1/commission-imports", data, request.param
    return "/api/v1/imports", make_pdf([example("000000001"), example("000000002")]), request.param


def upload_source(client, source, name="statement.pdf"):
    endpoint, data, _ = source
    response = client.post(endpoint, files=[("files", (name, data, "application/pdf"))])
    assert response.status_code == 200, response.text
    return response.json()["files"][0]


def clear(client, count):
    result = client.request("DELETE", "/api/v1/maintenance/policies", json={
        "confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": count,
    })
    assert result.status_code == 200, result.text


def test_outdated_nb_reupload_creates_fresh_review_for_corrected_contacts(client, postgres_engine):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import Import, ImportRow
    from app.parser import PARSER_VERSION

    source = ('/api/v1/imports', make_pdf([example()], neft_issued='-'), 'nb_statement')
    old = upload_source(client, source)
    with Session(postgres_engine) as session:
        session.get(Import, old['import_id']).parser_version = 'nb-statement-v1'
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == old['import_id']))
        raw.values = {**raw.values, 'mobile': example()['mobile'] + ' ISSUED ON -'}
        session.commit()
    assert client.post(f"/api/v1/imports/{old['import_id']}/commit", json={}).status_code == 200
    fresh = upload_source(client, source)
    assert fresh['import_id'] != old['import_id']
    assert fresh['duplicate_of_id'] == old['id']
    preview = client.get(f"/api/v1/imports/{fresh['import_id']}").json()
    assert preview['parser_version'] == PARSER_VERSION
    row = preview['rows'][0]
    assert row['values']['mobile'] == example()['mobile']
    assert row['requires_decision']
    assert client.post(f"/api/v1/imports/{fresh['import_id']}/commit", json={'decisions': [{
        'row_id': row['row_id'], 'action': 'apply', 'expected_version': row['current_version'],
    }]}).status_code == 200
    assert client.get('/api/v1/policies/000000001').json()['values']['mobile'] == example()['mobile']


def test_same_pdf_can_restore_deleted_policies_without_replaying_old_commit(client, source):
    original = upload_source(client, source)
    endpoint = f"/api/v1/imports/{original['import_id']}/commit"
    saved = client.post(endpoint, json={})
    assert saved.status_code == 200, saved.text
    assert saved.json()["inserted"] == 2
    original_rows = client.get(f"/api/v1/imports/{original['import_id']}").json()["rows"]
    clear(client, 2)

    # An old commit remains an idempotent receipt, even after deletion.
    assert client.post(endpoint, json={}).json() == saved.json()
    assert client.get("/api/v1/policies").json()["total"] == 0

    rebuilt = upload_source(client, source, "renamed.pdf")
    assert rebuilt["status"] == "processed", rebuilt
    assert rebuilt["import_id"] != original["import_id"]
    assert rebuilt["duplicate_of_id"] == original["id"]
    preview = client.get(f"/api/v1/imports/{rebuilt['import_id']}").json()
    assert preview["status"] == "preview"
    assert preview["document_type"] == source[2]
    assert preview["uploaded_file"]["original_filename"] == "renamed.pdf"
    assert preview["counts"] == {"new": 2}
    assert {r["row_id"] for r in preview["rows"]}.isdisjoint(r["row_id"] for r in original_rows)
    assert client.get("/api/v1/policies").json()["total"] == 0
    assert client.get(f"/api/v1/uploaded-files/{rebuilt['id']}/download").content == source[1]

    # A retry must find the new pending review, rather than the oldest completed import.
    retry = upload_source(client, source, "retry.pdf")
    assert retry["status"] == "duplicate"
    assert retry["import_id"] == rebuilt["import_id"]
    listed = {file["id"]: file for file in client.get("/api/v1/uploaded-files").json()["items"]}
    assert listed[original["id"]]["import_id"] == original["import_id"]
    assert listed[rebuilt["id"]]["import_id"] == rebuilt["import_id"]
    assert listed[retry["id"]]["import_id"] == rebuilt["import_id"]
    original_preview = client.get(f"/api/v1/imports/{original['import_id']}").json()
    assert original_preview["status"] == "committed"
    assert original_preview["commit_result"]["inserted"] == 2

    rebuilt_endpoint = f"/api/v1/imports/{rebuilt['import_id']}/commit"
    result = client.post(rebuilt_endpoint, json={})
    assert result.status_code == 200, result.text
    assert result.json()["inserted"] == 2
    assert client.post(rebuilt_endpoint, json={}).json() == result.json()
    assert client.get("/api/v1/policies").json()["total"] == 2
    assert {policy["fc_code"] for policy in client.get("/api/v1/policies").json()["items"]} == {"FC00001", "FC00002"}
    for row in preview["rows"]:
        policy = client.get(f"/api/v1/policies/{row['values']['policy_number']}").json()
        # Commission imports intentionally leave source_page unmapped.
        for key, value in row["values"].items():
            if source[2] != "commission_bill" or key != "source_page":
                assert policy["values"][key] == value
        assert policy["metadata"]["last_import_id"] == rebuilt["import_id"]
        assert policy["metadata"]["created_from_commission_bill"] == (
            "yes" if source[2] == "commission_bill" else "no"
        )

    # Repeating the delete/re-import cycle must also work.
    clear(client, 2)
    again = upload_source(client, source)
    assert again["status"] == "processed"
    assert again["import_id"] not in {original["import_id"], rebuilt["import_id"]}
    assert client.post(f"/api/v1/imports/{again['import_id']}/commit", json={}).status_code == 200
    assert {policy["fc_code"] for policy in client.get("/api/v1/policies").json()["items"]} == {"FC00001", "FC00002"}


def test_reimport_missing_rows_still_requires_review_of_existing_changed_policy(client, source):
    original = upload_source(client, source)
    assert client.post(f"/api/v1/imports/{original['import_id']}/commit", json={}).status_code == 200
    clear(client, 2)
    assert client.post("/api/v1/policies", json={
        "policy_number": "000000001", "policy_holder": "Manually saved name",
    }).status_code == 201
    rebuilt = upload_source(client, source)
    assert rebuilt["status"] == "processed", rebuilt
    preview = client.get(f"/api/v1/imports/{rebuilt['import_id']}").json()
    assert preview["counts"] == {"update": 1, "new": 1}
    endpoint = f"/api/v1/imports/{rebuilt['import_id']}/commit"
    assert client.post(endpoint, json={}).status_code == 409
    assert client.get("/api/v1/policies/000000002").status_code == 404
    assert client.get("/api/v1/policies/000000001").json()["values"]["policy_holder"] == "Manually saved name"
    changed = next(row for row in preview["rows"] if row["requires_decision"])
    result = client.post(endpoint, json={"decisions": [{
        "row_id": changed["row_id"], "action": "skip",
    }]})
    assert result.status_code == 200, result.text
    assert result.json()["inserted"] == result.json()["skipped"] == 1
    assert client.get("/api/v1/policies").json()["total"] == 2
    assert client.get("/api/v1/policies/000000001").json()["values"]["policy_holder"] == "Manually saved name"


def test_archived_policies_do_not_trigger_reimport(client, source):
    original = upload_source(client, source)
    assert client.post(f"/api/v1/imports/{original['import_id']}/commit", json={}).status_code == 200
    assert client.delete("/api/v1/policies/000000001?expected_version=1").status_code == 200
    repeated = upload_source(client, source)
    assert repeated["status"] == "duplicate"
    assert repeated["import_id"] == original["import_id"]
    assert client.get("/api/v1/policies/000000001").status_code == 404
