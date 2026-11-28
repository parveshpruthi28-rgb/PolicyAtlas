import os
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.fpr_parser import FPR_FIELDS, extract_fpr
from app.models import DEFAULT_WORKSPACE_ID, Import, ImportRow, PolicyMetadata
from app.parser import ExtractionError
from tests.fpr_factory import make_fpr
from tests.pdf_factory import example, make_pdf
from tests.test_commission_api import apply, commit, preview
from tests.test_workspaces import accounts as accounts
from tests.test_workspaces import workspace


def upload_fpr(client, *, data=None, **kwargs):
    response = client.post("/api/v1/fpr-imports", files=[("files", ("receipt.pdf", data or make_fpr(), "application/pdf"))], **kwargs)
    assert response.status_code == 200, response.text
    file = response.json()["files"][0]
    assert file["status"] in {"processed", "duplicate"}, file
    return file


@pytest.mark.parametrize("watermark", [False, True])
def test_extracts_life_assured_dob_and_completes_due_day_from_commencement(watermark):
    result = extract_fpr(make_fpr(watermark=watermark))
    row = result.rows[0]
    assert row["policy_number"] == "000123456" and row["date_of_birth"] == "30/07/1990"
    assert row["commencement_date"] == "15/05/2026" and row["maturity_date"] == "15/05/2042"
    assert row["term"] == "016" and row["ppt"] == "010" and row["sum_assured"] == "00300000"
    assert row["mode"] == "H" and row["fup_date"] == "15/11/2026" and row["mobile"] == ""
    assert row["agent_code"] == "0007123R"
    assert row["base_premium"] == row["total_premium"] == "0013753"
    assert row["nominee"] == "Sample Nominee" and row["address"] == "House 01, Sample Lane, 001234"
    assert result.details[0]["fpr"]["next_premium_due"] == "11/2026"
    assert any("FUP day taken" in warning for warning in result.warnings[0])


def test_full_dates_mobile_and_ambiguous_mode_handling():
    row = extract_fpr(make_fpr(due="20-11-2026", mobile="0001234567")).rows[0]
    assert row["fup_date"] == "20/11/2026" and row["mobile"] == "0001234567"
    result = extract_fpr(make_fpr(due="11/2026", mode="12", dob="31-02-1990"))
    assert result.rows[0]["mode"] == result.rows[0]["date_of_birth"] == ""
    assert any("ambiguous" in warning for warning in result.warnings[0])
    assert extract_fpr(make_fpr(mode="Q")).rows[0]["mode"] == "Q"


@pytest.mark.parametrize("source,expected", [
    ("Monthly", "M"), ("monthly", "M"), (" MONTHLY ", "M"),
    ("Quarterly", "Q"), ("Half Yearly", "H"), ("Half-Yearly", "H"),
    ("Halfyearly", "H"), ("Semi-Annual", "H"), ("Semi Annually", "H"),
    ("Yearly", "Y"), ("Annual", "Y"), ("Annually", "Y"),
    ("Single Premium", "SINGLE"), ("Single", "SINGLE"),
    ("MLY", "MLY"), ("QLY", "QLY"), ("HLY", "HLY"), ("YLY", "YLY"),
])
def test_full_payment_mode_names_are_recognized(source, expected):
    result = extract_fpr(make_fpr(mode=source))
    assert result.rows[0]["mode"] == expected
    assert result.details[0]["fpr"]["mode_of_premium"] == source.strip()
    assert not any("ambiguous" in warning for warning in result.warnings[0])


@pytest.mark.parametrize("source", ["Bi Monthly", "Monthly/Quarterly", "Unknown", "2"])
def test_unrecognized_payment_modes_still_require_manual_selection(source):
    result = extract_fpr(make_fpr(mode=source))
    assert result.rows[0]["mode"] == ""
    assert any("ambiguous" in warning for warning in result.warnings[0])


def test_monthly_fpr_with_next_due_in_following_month():
    result = extract_fpr(make_fpr(mode="Monthly", commencement="25-09-2026", due="10/2026"))
    assert result.rows[0]["mode"] == "M"
    assert result.rows[0]["fup_date"] == "25/10/2026"


@pytest.mark.parametrize("commencement,due", [("31-05-2026", "02/2027"), ("bad", "11/2026"), ("15-05-2026", "13/2026")])
def test_invalid_doc_or_impossible_due_day_requires_review(commencement, due):
    result = extract_fpr(make_fpr(commencement=commencement, due=due))
    assert result.rows[0]["fup_date"] == ""
    assert any("fup_date" in note or "day does not exist" in note for note in result.warnings[0])


@pytest.mark.parametrize("data", [b"not-pdf", make_pdf([example()])])
def test_wrong_documents_are_rejected(data):
    with pytest.raises(ExtractionError):
        extract_fpr(data)


def test_private_fpr_sample_if_supplied():
    sample = os.environ.get("FPR_SAMPLE_PDF")
    if not sample:
        pytest.skip("Set FPR_SAMPLE_PDF for the private receipt acceptance check")
    result = extract_fpr(Path(sample).read_bytes())
    assert len(result.rows) == 1 and result.rows[0]["policy_number"]
    assert result.rows[0]["date_of_birth"] and result.rows[0]["address"]
    assert result.rows[0]["agent_code"] and result.rows[0]["base_premium"]
    assert result.rows[0]["mode"]
    assert result.rows[0]["total_premium"] == result.rows[0]["base_premium"]
    assert result.rows[0]["fup_date"].split("/")[0] == result.rows[0]["commencement_date"].split("/")[0]


@pytest.mark.integration
def test_existing_policy_fills_only_blank_fields_and_keeps_flags_fc_code_and_history(client, postgres_engine):
    original = client.post("/api/v1/policies", json={"policy_number": "000123456", "policy_holder": "Keep Name", "date_of_birth": "01/01/1980", "address": "Keep Address", "mobile": "KEEP", "term": "0", "ppt": " \t", "manual_status": "surrender", "f_code": "FKEEP"}).json()
    with Session(postgres_engine) as session:
        metadata = session.get(PolicyMetadata, (DEFAULT_WORKSPACE_ID, "000123456"))
        metadata.created_from_commission_bill = metadata.updated_from_commission_bill = "yes"
        session.commit()
    original = client.get("/api/v1/policies/000123456").json()
    file = upload_fpr(client)
    row = preview(client, file)["rows"][0]
    assert row["proposed_action"] == "update"
    assert "date_of_birth" not in row["changes"] and "address" not in row["changes"]
    assert "ppt" in row["changes"]
    assert commit(client, file).status_code == 409
    response = commit(client, file, [apply(row)])
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 1
    after = client.get("/api/v1/policies/000123456").json()
    for field, value in original["values"].items():
        if field not in FPR_FIELDS or value.strip():
            assert after["values"][field] == value
    assert after["values"]["ppt"] == "010" and after["values"]["fup_date"] == "15/11/2026"
    assert after["values"]["agent_code"] == "0007123R"
    assert after["values"]["base_premium"] == after["values"]["total_premium"] == "0013753"
    assert after["fc_code"] == original["fc_code"] and after["status"] == "surrender"
    assert after["metadata"]["created_from_commission_bill"] == original["metadata"]["created_from_commission_bill"]
    assert commit(client, file, [apply(row)]).json() == response.json()
    history = client.get("/api/v1/policies/000123456/history").json()["items"][0]
    assert history["action"] == "fpr_update" and history["source_document_type"] == "fpr"
    assert client.get("/api/v1/uploaded-files", params={"document_type": "fpr"}).json()["total"] == 1


@pytest.mark.integration
@pytest.mark.parametrize(
    "saved,due,expected",
    [
        ("", "11/2026", "15/11/2026"),
        ("15/10/2026", "11/2026", "15/11/2026"),
        ("31/12/2025", "11/2026", "15/11/2026"),
        ("15/11/2026", "11/2026", "15/11/2026"),
        ("16/11/2026", "11/2026", "16/11/2026"),
        ("01/01/2027", "11/2026", "01/01/2027"),
        ("N/A", "11/2026", "N/A"),
        ("15/10/2026", "invalid", "15/10/2026"),
        ("", "invalid", ""),
    ],
)
def test_fpr_fup_preview_and_commit_only_advance_valid_dates(client, saved, due, expected):
    response = client.post("/api/v1/policies", json={
        "policy_number": "000123456", "fup_date": saved, "term": "KEEP",
    })
    assert response.status_code == 201
    file = upload_fpr(client, data=make_fpr(due=due))
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == expected
    assert ("fup_date" in row["changes"]) == (saved != expected)
    assert "term" not in row["changes"]
    response = commit(client, file, [apply(row)])
    assert response.status_code == 200, response.text
    values = client.get("/api/v1/policies/000123456").json()["values"]
    assert values["fup_date"] == expected
    assert values["term"] == "KEEP"


@pytest.mark.integration
def test_new_policy_requires_add_policy_link_and_preserves_original_receipt(client):
    file = upload_fpr(client)
    staged = preview(client, file)["rows"][0]
    assert staged["proposed_action"] == "skipped"
    assert client.get("/api/v1/policies").json()["total"] == 0
    response = client.post("/api/v1/policies", json={**staged["values"], "fpr_import_id": file["import_id"], "fup_date": "15/11/2026"})
    assert response.status_code == 201, response.text
    assert response.json()["fc_code"] == "FC00001"
    assert response.json()["metadata"]["last_import_id"] == file["import_id"]
    assert preview(client, file)["status"] == "committed"
    assert commit(client, file).json()["inserted"] == 1
    history = client.get("/api/v1/policies/000123456/history").json()["items"]
    assert history[0]["action"] == "fpr_create" and history[0]["source_filename"] == "receipt.pdf"
    assert client.get(f"/api/v1/uploaded-files/{file['id']}/download").content.startswith(b"%PDF-")


@pytest.mark.integration
def test_unmatched_outside_upload_does_not_create_and_can_be_reuploaded(client):
    file = upload_fpr(client)
    assert commit(client, file).json()["skipped"] == 1
    assert client.get("/api/v1/policies").json()["total"] == 0
    fresh = upload_fpr(client)
    assert fresh["import_id"] != file["import_id"]


@pytest.mark.integration
def test_stale_version_and_overrides_never_overwrite_values(client):
    client.post("/api/v1/policies", json={"policy_number": "000123456"})
    file = upload_fpr(client)
    row = preview(client, file)["rows"][0]
    injected = commit(client, file, [{**apply(row), "overrides": {"term": "999"}}])
    assert injected.status_code == 422
    client.patch("/api/v1/policies/000123456", json={"expected_version": 1, "values": {"date_of_birth": "MANUAL"}})
    assert commit(client, file, [apply(row)]).status_code == 409
    updated = preview(client, file)["rows"][0]
    assert commit(client, file, [apply(updated)]).status_code == 200
    assert client.get("/api/v1/policies/000123456").json()["values"]["date_of_birth"] == "MANUAL"


@pytest.mark.integration
def test_saved_agency_premiums_and_doc_are_kept_and_due_day_uses_receipt_doc(client):
    saved = {"policy_number": "000123456", "agent_code": "KEEP-AGENCY", "base_premium": "0", "total_premium": "00001", "commencement_date": "01/05/2026"}
    assert client.post("/api/v1/policies", json=saved).status_code == 201
    file = upload_fpr(client)
    row = preview(client, file)["rows"][0]
    assert all(field not in row["changes"] for field in ["agent_code", "base_premium", "total_premium", "commencement_date"])
    assert commit(client, file, [apply(row)]).status_code == 200
    values = client.get("/api/v1/policies/000123456").json()["values"]
    assert all(values[field] == value for field, value in saved.items())
    assert values["fup_date"] == "15/11/2026"


@pytest.mark.integration
def test_creation_rejects_mismatched_discarded_and_foreign_receipts(client, accounts):
    alice = workspace(client, accounts, "alice")
    file = upload_fpr(client, headers=accounts("alice"))
    body = {"policy_number": "WRONG", "fpr_import_id": file["import_id"]}
    assert client.post("/api/v1/policies", headers=accounts("alice"), json=body).status_code == 422
    body["policy_number"] = "000123456"
    assert client.post("/api/v1/policies", headers=accounts("bob"), json=body).status_code == 404
    assert client.post("/api/v1/fpr-imports", headers=accounts("bob", alice), files=[("files", ("fpr.pdf", make_fpr()))]).status_code == 403
    assert client.post(f"/api/v1/imports/{file['import_id']}/discard", headers=accounts("alice"), json={}).status_code == 200
    assert client.post("/api/v1/policies", headers=accounts("alice"), json=body).status_code == 409


@pytest.mark.integration
def test_archived_policy_and_tampered_extra_fields_are_protected(client, postgres_engine):
    client.post("/api/v1/policies", json={"policy_number": "000123456"})
    file = upload_fpr(client)
    with Session(postgres_engine) as session:
        row = session.scalar(select(ImportRow).where(ImportRow.import_id == file["import_id"]))
        row.values = {**row.values, "f_code": "BAD", "plan": "BAD", "source_page": "BAD"}
        session.commit()
    row = preview(client, file)["rows"][0]
    assert commit(client, file, [apply(row)]).status_code == 200
    policy = client.get("/api/v1/policies/000123456").json()
    assert policy["values"]["f_code"] == policy["values"]["plan"] == policy["values"]["source_page"] == ""
    assert client.delete(f"/api/v1/policies/000123456?expected_version={policy['metadata']['version']}").status_code == 200
    fresh = upload_fpr(client)
    assert preview(client, fresh)["rows"][0]["proposed_action"] == "archived"
    assert commit(client, fresh).status_code == 409


@pytest.mark.integration
@pytest.mark.parametrize("saved_mode,expected", [("", "M"), ("H", "H")])
def test_monthly_upload_fills_blank_mode_and_preserves_saved_mode(client, saved_mode, expected):
    client.post("/api/v1/policies", json={"policy_number": "000123456", "mode": saved_mode})
    file = upload_fpr(client, data=make_fpr(mode="Monthly"))
    row = preview(client, file)["rows"][0]
    assert ("mode" in row["changes"]) == (not saved_mode)
    response = commit(client, file, [apply(row)])
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/policies/000123456").json()["values"]["mode"] == expected


@pytest.mark.integration
def test_reupload_reparses_old_payment_mode_preview_without_changing_original(client, postgres_engine):
    data = make_fpr(mode="Monthly")
    original = upload_fpr(client, data=data)
    # Model a pending receipt extracted before full mode names were supported.
    with Session(postgres_engine) as session:
        draft = session.get(Import, original["import_id"])
        draft.parser_version = "lic-fpr-v2"
        row = session.scalar(select(ImportRow).where(ImportRow.import_id == draft.id))
        row.values = {**row.values, "mode": ""}
        session.commit()
    fresh = upload_fpr(client, data=data)
    assert fresh["import_id"] != original["import_id"]
    assert preview(client, fresh)["rows"][0]["values"]["mode"] == "M"
    assert preview(client, original)["rows"][0]["values"]["mode"] == ""
    assert client.get(f"/api/v1/uploaded-files/{original['id']}/download").content == data


@pytest.mark.parametrize('borders,shift', [(True, 0), (False, 0), (False, 8)])
def test_positioned_labels_support_rounded_and_borderless_receipts(borders, shift):
    from tests.fpr_factory import make_fpr_cards

    result = extract_fpr(make_fpr_cards(borders=borders, shift=shift))
    row = result.rows[0]
    assert row['policy_number'] == '000987654' and row['policy_holder'] == 'Sample Child'
    assert row['date_of_birth'] == '29/03/2011'  # Not the proposer's DOB.
    assert row['commencement_date'] == '15/11/2026' and row['fup_date'] == '15/05/2027'
    assert row['maturity_date'] == '15/11/2051' and row['term'] == '25' and row['ppt'] == '16'
    assert row['sum_assured'] == '00500000' and row['base_premium'] == row['total_premium'] == '0012823'
    assert row['mode'] == 'H' and row['agent_code'] == '0007123R'
    assert row['mobile'] == '0001234567' and row['nominee'] == 'Sample Nominee'
    assert row['address'] == 'House 01, Sample Lane Sample Town, Punjab 001234'
    assert any('FUP day taken' in note for note in result.warnings[0])


def test_conflicting_risk_and_commencement_dates_require_review():
    from tests.fpr_factory import make_fpr_cards

    with pytest.raises(ExtractionError, match='Conflicting FPR values for commencement_date'):
        extract_fpr(make_fpr_cards(conflicting_risk=True))


@pytest.mark.integration
def test_card_layout_upload_and_add_policy_preserve_extracted_fields(client):
    from tests.fpr_factory import make_fpr_cards

    file = upload_fpr(client, data=make_fpr_cards(borders=False))
    row = preview(client, file)['rows'][0]
    assert not row['errors']
    assert row['values']['policy_number'] == '000987654'
    created = client.post('/api/v1/policies', json={**row['values'], 'fpr_import_id': file['import_id']})
    assert created.status_code == 201, created.text
    saved = created.json()['values']
    for key in ['policy_holder', 'date_of_birth', 'commencement_date', 'fup_date', 'term', 'ppt',
                'mode', 'agent_code', 'sum_assured', 'base_premium', 'total_premium', 'address', 'mobile', 'nominee']:
        assert saved[key] == row['values'][key]
