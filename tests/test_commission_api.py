import os
from pathlib import Path

import pytest

from app.commission_parser import COMMISSION_FIELDS
from tests.commission_factory import commission_row, make_commission_pdf
from tests.pdf_factory import example
from tests.test_api import upload

pytestmark = pytest.mark.integration


def commission_upload(client, rows=None, *, data=None, name="commission.pdf", endpoint="/api/v1/commission-imports"):
    result = client.post(endpoint, files=[("files", (name, data or make_commission_pdf(rows or [commission_row()]), "application/pdf"))])
    assert result.status_code == 200, result.text
    return result.json()["files"][0]


def preview(client, file):
    return client.get(f"/api/v1/imports/{file['import_id']}").json()


def commit(client, file, decisions=None):
    return client.post(f"/api/v1/imports/{file['import_id']}/commit", json={"decisions": decisions or []})


def apply(row):
    return {"row_id": row["row_id"], "action": "apply", "expected_version": row["current_version"]}


def test_new_policy_flags_source_and_duplicate_idempotency(client):
    data = make_commission_pdf([commission_row()])
    file = commission_upload(client, data=data)
    assert file["document_type"] == "commission_bill"
    assert file["status"] == "processed"
    assert client.get("/api/v1/policies").json()["total"] == 0
    draft = preview(client, file)
    assert draft["document_type"] == "commission_bill"
    assert draft["counts"] == {"new": 1}
    assert commit(client, file).json()["inserted"] == 1
    policy = client.get("/api/v1/policies/000000001").json()
    assert policy["values"]["base_premium"] == policy["values"]["total_premium"] == "002283.00"
    assert policy["values"]["date_of_birth"] == policy["values"]["source_page"] == ""
    assert policy["values"]["ppt"] == "015" and policy["values"]["term"] == ""
    assert policy["metadata"]["created_from_commission_bill"] == "yes"
    assert policy["metadata"]["updated_from_commission_bill"] == "no"
    history = client.get("/api/v1/policies/000000001/history").json()["items"]
    assert history[0]["action"] == "commission_create"
    assert history[0]["source_filename"] == "commission.pdf"
    assert history[0]["source_document_type"] == "commission_bill"
    repeated = commission_upload(client, data=data, name="same-content.pdf")
    assert repeated["status"] == "duplicate" and repeated["import_id"] == file["import_id"]
    assert commit(client, repeated).json()["inserted"] == 1  # Idempotent summary, no second insertion.
    assert client.get("/api/v1/policies").json()["total"] == 1
    assert client.get("/api/v1/policies/000000001").json()["metadata"]["version"] == 1


def test_update_preserves_all_unmapped_fields_requires_version_and_flags_are_sticky(client):
    original = {**example(), "source_page": "8", "term": "025", "ppt": "010"}
    assert client.post("/api/v1/policies", json=original).status_code == 201
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    assert row["changes"]["ppt"] == {"current": "010", "incoming": "015"}
    assert "term" not in row["changes"]
    assert row["values"]["term"] == "025"
    assert commit(client, file).status_code == 409
    assert commit(client, file, [apply(row)]).json()["updated"] == 1
    policy = client.get("/api/v1/policies/000000001").json()
    for key in {"date_of_birth", "mobile", "address", "agent_code", "sum_assured", "term", "mode", "nominee", "neft", "maturity_date", "source_page", "email", "f_code"}:
        assert policy["values"][key] == original[key]
    assert policy["values"]["ppt"] == "015"
    assert policy["metadata"]["created_from_commission_bill"] == "no"
    assert policy["metadata"]["updated_from_commission_bill"] == "yes"
    # A later NB import must not clear persistent commission provenance.
    nb = upload(client)
    nb_row = preview(client, nb)["rows"][0]
    assert commit(client, nb, [apply(nb_row)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["metadata"]["updated_from_commission_bill"] == "yes"
    assert client.get("/api/v1/policies?commission_source=updated").json()["total"] == 1
    assert client.get("/api/v1/policies?commission_source=created").json()["total"] == 0


def test_grouping_latest_due_and_source_conflict_cannot_bypass_review(client):
    file = commission_upload(client, [commission_row(due="15/01/2027"), commission_row(due="15/12/2026")])
    draft = preview(client, file)
    assert draft["total_rows"] == 1 and draft["source_totals"]["source_rows"] == 2
    assert draft["rows"][0]["values"]["fup_date"] == ""
    assert draft["rows"][0]["source_details"]["selected_serial"] == 1
    assert draft["rows"][0]["source_details"]["fup_calculation"]["source_due_date"] == "15/01/2027"
    assert commit(client, file).json()["inserted"] == 1
    assert client.get("/api/v1/policies/000000001").json()["values"]["total_premium"] == "002283.00"
    conflict = commission_upload(client, [commission_row("000000002"), commission_row("000000002", name="DIFFERENT PERSON")])
    row = preview(client, conflict)["rows"][0]
    assert row["proposed_action"] == "conflict" and row["requires_decision"]
    assert commit(client, conflict).status_code == 409
    assert commit(client, conflict, [{"row_id": row["row_id"], "action": "apply"}]).status_code == 200


@pytest.mark.parametrize("existing", [False, True])
def test_pending_older_parser_maps_legacy_tm_to_ppt_without_modifying_raw_rows(client, postgres_engine, existing):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import Import, ImportRow

    if existing:
        client.post("/api/v1/policies", json=example(term="025", ppt="010"))
    file = commission_upload(client, [commission_row(term="007")])
    with Session(postgres_engine) as session:
        session.get(Import, file["import_id"]).parser_version = "agency-commission-v2"
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file["import_id"]))
        raw.values = {**raw.values, "term": "007", "ppt": ""}
        session.commit()
    row = preview(client, file)["rows"][0]
    assert row["values"]["ppt"] == "007"
    assert "term" not in row["changes"]
    assert commit(client, file, [apply(row)]).status_code == 200
    saved = client.get("/api/v1/policies/000000001").json()["values"]
    assert saved["ppt"] == "007" and saved["term"] == ("025" if existing else "")
    with Session(postgres_engine) as session:
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file["import_id"]))
        assert raw.values["term"] == "007" and raw.values["ppt"] == ""


def test_later_fup_is_preserved_and_unmapped_overrides_rejected(client):
    client.post("/api/v1/policies", json={"policy_number": "000000001", "fup_date": "01/01/2027", "mobile": "000001", "mode": "M"})
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == "01/01/2027"
    assert "fup_date" not in row["changes"]
    assert "equal to or later" in row["source_details"]["fup_calculation"]["reason"]
    assert commit(client, file, [{**apply(row), "overrides": {"mobile": "CHANGED"}}]).status_code == 422
    assert client.get("/api/v1/policies/000000001").json()["values"]["mobile"] == "000001"
    # A concurrent edit invalidates the old review version and the import is atomic.
    client.patch("/api/v1/policies/000000001", json={"expected_version": 1, "values": {"email": "updated@example.test"}})
    assert commit(client, file, [apply(row)]).status_code == 409
    assert client.get("/api/v1/policies/000000001").json()["metadata"]["updated_from_commission_bill"] == "no"


def test_wrong_upload_type_fails_and_history_filter_distinguishes_types(client):
    data = make_commission_pdf([commission_row()])
    wrong = commission_upload(client, data=data, endpoint="/api/v1/imports")
    assert wrong["status"] == "failed" and wrong["document_type"] == "nb_statement"
    correct = commission_upload(client, data=data)
    assert correct["status"] == "processed"  # Failed/wrong-type upload does not poison deduplication.
    result = client.get("/api/v1/uploaded-files?document_type=commission_bill").json()
    assert result["total"] == 1 and result["items"][0]["id"] == correct["id"]
    assert client.get("/api/v1/uploaded-files?document_type=unknown").status_code == 422
    assert client.post("/api/v1/commission-imports", files=[("files", ("x.pdf", data))], headers={"Authorization": ""}).status_code == 401


def test_commission_import_cannot_reactivate_archived_policy(client):
    client.post("/api/v1/policies", json={"policy_number": "000000001"})
    client.delete("/api/v1/policies/000000001?expected_version=1")
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    assert row["proposed_action"] == "archived"
    assert commit(client, file, [apply(row)]).status_code == 409
    assert commit(client, file, [{"row_id": row["row_id"], "action": "skip"}]).json()["skipped"] == 1
    assert client.get("/api/v1/policies").json()["total"] == 0


def test_commission_created_and_updated_flags_persist_and_identical_rows_do_not_mark_updates(client):
    first = commission_upload(client)
    assert commit(client, first).json()["inserted"] == 1
    identical = commission_upload(client, [commission_row(cbo="OTHER")])
    assert preview(client, identical)["counts"] == {"unchanged": 1}
    assert commit(client, identical).json()["unchanged"] == 1
    record = client.get("/api/v1/policies/000000001").json()
    assert record["metadata"]["version"] == 1
    assert record["metadata"]["updated_from_commission_bill"] == "no"
    updated = commission_upload(client, [commission_row(due="28/09/2026", premium="003000.00")])
    row = preview(client, updated)["rows"][0]
    assert commit(client, updated, [apply(row)]).json()["updated"] == 1
    metadata = client.get("/api/v1/policies/000000001").json()["metadata"]
    assert metadata["created_from_commission_bill"] == metadata["updated_from_commission_bill"] == "yes"
    client.patch("/api/v1/policies/000000001", json={"expected_version": 2, "values": {"mobile": "000001"}})
    metadata = client.get("/api/v1/policies/000000001").json()["metadata"]
    assert metadata["created_from_commission_bill"] == metadata["updated_from_commission_bill"] == "yes"


def test_user_samples_nb_then_commission_import_preserves_unmapped_policy_fields(client):
    nb_path, commission_path = os.environ.get("SAMPLE_PDF"), os.environ.get("COMMISSION_SAMPLE_PDF")
    if not nb_path or not commission_path:
        pytest.skip("Supply both PDF samples to test their combined import")
    nb = upload(client, content=Path(nb_path).read_bytes())
    assert nb["status"] == "processed"
    assert commit(client, nb).status_code == 200
    original = {r["values"]["policy_number"]: r["values"] for r in client.get("/api/v1/policies?limit=200").json()["items"]}
    file = commission_upload(client, data=Path(commission_path).read_bytes())
    assert file["status"] == "processed"
    draft = preview(client, file)
    assert draft["total_rows"] == 87 and draft["source_totals"]["source_rows"] == 93
    overlap = {r["values"]["policy_number"] for r in draft["rows"]} & set(original)
    assert overlap, "The samples should exercise real policy-number matching"
    response = commit(client, file, [apply(row) for row in draft["rows"] if row["requires_decision"]])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["inserted"] + result["updated"] + result["unchanged"] == 87
    assert result["inserted"] == 87 - len(overlap)
    final = {}
    offset = 0
    while True:
        page = client.get(f"/api/v1/policies?limit=200&offset={offset}").json()
        final.update({r["values"]["policy_number"]: r for r in page["items"]})
        offset += len(page["items"])
        if offset >= page["total"]:
            break
    for row in draft["rows"]:
        number = row["values"]["policy_number"]
        for key in COMMISSION_FIELDS:
            assert final[number]["values"][key] == row["values"][key]
        if number in overlap:
            for key in set(original[number]) - COMMISSION_FIELDS:
                assert final[number]["values"][key] == original[number][key]
        else:
            assert final[number]["metadata"]["created_from_commission_bill"] == "yes"


@pytest.mark.parametrize("existing", [False, True])
def test_header_agent_code_is_reviewed_and_saved_for_new_and_matching_policies(client, existing):
    if existing:
        assert client.post("/api/v1/policies", json=example(agent_code="OLD")).status_code == 201
    file = commission_upload(client, data=make_commission_pdf([commission_row()], agent_code="LIC0084213R"))
    row = preview(client, file)["rows"][0]
    assert row["values"]["agent_code"] == "0084213R"
    assert client.get("/api/v1/agent-codes").json()["items"] == (["OLD"] if existing else [])
    if existing:
        assert row["changes"]["agent_code"] == {"current": "OLD", "incoming": "0084213R"}
        assert commit(client, file).status_code == 409
    result = commit(client, file, [apply(row)] if existing else [])
    assert result.status_code == 200, result.text
    saved = client.get("/api/v1/policies/000000001").json()
    assert saved["values"]["agent_code"] == "0084213R"
    assert client.get("/api/v1/agent-codes").json()["items"] == ["0084213R"]
    assert client.get("/api/v1/policies?agent_code=0084213R").json()["total"] == 1
    history = client.get("/api/v1/policies/000000001/history").json()["items"][0]
    assert history["after"]["agent_code"] == "0084213R"
    if existing:
        assert history["before"]["agent_code"] == "OLD"


@pytest.mark.parametrize("legacy", [False, True])
def test_missing_or_legacy_header_keeps_saved_agent_code(client, postgres_engine, legacy):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import Import, ImportRow

    client.post("/api/v1/policies", json=example(agent_code="001234R"))
    file = commission_upload(client)
    if legacy:
        with Session(postgres_engine) as session:
            session.get(Import, file["import_id"]).parser_version = "agency-commission-v3"
            raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file["import_id"]))
            raw.source_details = {key: value for key, value in raw.source_details.items() if key != "agent_code_headers"}
            raw.warnings = []
            session.commit()
    row = preview(client, file)["rows"][0]
    assert row["values"]["agent_code"] == "001234R"
    assert "agent_code" not in row["changes"]
    assert any("gent code" in warning for warning in row["warnings"])
    assert commit(client, file, [apply(row)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["agent_code"] == "001234R"


@pytest.mark.parametrize("already_committed", [False, True])
def test_reupload_v3_bill_reads_header_into_fresh_review(client, postgres_engine, already_committed):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.models import Import, ImportRow

    data = make_commission_pdf([commission_row()], agent_code="LIC0084213R")
    old = commission_upload(client, data=data)
    with Session(postgres_engine) as session:
        session.get(Import, old["import_id"]).parser_version = "agency-commission-v3"
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == old["import_id"]))
        raw.values = {**raw.values, "agent_code": ""}
        raw.source_details = {key: value for key, value in raw.source_details.items() if key != "agent_code_headers"}
        session.commit()
    if already_committed:
        assert commit(client, old).status_code == 200
        assert client.get("/api/v1/policies/000000001").json()["values"]["agent_code"] == ""
    fresh = commission_upload(client, data=data)
    assert fresh["import_id"] != old["import_id"]
    row = preview(client, fresh)["rows"][0]
    assert row["values"]["agent_code"] == "0084213R"
    assert not row["conflicting_import_ids"]
    assert commit(client, fresh, [apply(row)] if already_committed else []).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["agent_code"] == "0084213R"
