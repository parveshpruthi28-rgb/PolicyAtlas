import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ImportRow
from tests.commission_factory import commission_row
from tests.pdf_factory import example
from tests.test_api import upload
from tests.test_commission_api import apply, commission_upload, commit, preview

pytestmark = pytest.mark.integration
PROTECTED = {
    "policy_holder", "plan", "ppt", "fup_date", "commencement_date",
    "base_premium", "total_premium",
}


def saved(client):
    response = client.get("/api/v1/policies/000000001")
    assert response.status_code == 200, response.text
    return response.json()


def save_preview(client, file):
    assert file["import_id"], file
    rows = preview(client, file)["rows"]
    result = commit(client, file, [apply(row) for row in rows if row["requires_decision"]])
    assert result.status_code == 200, result.text
    return result.json()


@pytest.fixture(params=["created", "updated", "both"])
def commission_policy(client, request):
    if request.param == "updated":
        assert client.post("/api/v1/policies", json=example()).status_code == 201
    first = commission_upload(client)
    save_preview(client, first)
    if request.param == "both":
        second = commission_upload(client, [commission_row(premium="003000.00")])
        save_preview(client, second)
    result = saved(client)
    assert result["metadata"]["created_from_commission_bill"] == ("no" if request.param == "updated" else "yes")
    assert result["metadata"]["updated_from_commission_bill"] == ("no" if request.param == "created" else "yes")
    return result


def test_nb_preserves_commission_values_populates_remaining_fields_and_flags(client, postgres_engine, commission_policy):
    before = commission_policy
    incoming = example(
        policy_holder="NB PERSON", plan="009", ppt="020", term="025",
        fup_date="01/01/2030", commencement_date="01/01/2010",
        base_premium="00111", total_premium="00222", f_code="FAMILY1",
        mobile="0009876", email="nb@example.test", nominee="NB NOMINEE",
    )
    file = upload(client, [incoming])
    row = preview(client, file)["rows"][0]
    assert set(row["preserved_commission_fields"]) == PROTECTED
    assert not (PROTECTED & row["changes"].keys())
    for field in PROTECTED:
        assert row["values"][field] == before["values"][field]
        assert row["preserved_commission_fields"][field] == {
            "current": before["values"][field], "incoming": incoming[field],
        }
    assert any("Commission-sourced values are preserved" in message for message in row["warnings"])
    assert save_preview(client, file)["updated"] == 1
    after = saved(client)
    for field in PROTECTED:
        assert after["values"][field] == before["values"][field]
    for field in set(incoming) - PROTECTED - {"source_page"}:
        assert after["values"][field] == incoming[field]
    for flag in ("created_from_commission_bill", "updated_from_commission_bill"):
        assert after["metadata"][flag] == before["metadata"][flag]
    history = client.get("/api/v1/policies/000000001/history").json()["items"][0]
    assert history["action"] == "import_update"
    assert all(history["before"][field] == history["after"][field] for field in PROTECTED)
    with Session(postgres_engine) as session:
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file["import_id"]))
        assert all(raw.values[field] == incoming[field] for field in PROTECTED)


def test_protected_blank_values_stay_blank(client):
    first = commission_upload(client)
    save_preview(client, first)
    assert client.patch("/api/v1/policies/000000001", json={
        "expected_version": 1, "values": dict.fromkeys(PROTECTED, ""),
    }).status_code == 200
    file = upload(client)
    row = preview(client, file)["rows"][0]
    assert all(row["values"][field] == "" for field in PROTECTED)
    save_preview(client, file)
    assert all(saved(client)["values"][field] == "" for field in PROTECTED)
    assert saved(client)["values"]["f_code"] == "F001"


def test_only_protected_differences_are_unchanged_and_api_overrides_cannot_bypass_guard(client):
    save_preview(client, commission_upload(client))
    save_preview(client, upload(client))  # Fill NB-owned fields once.
    before = saved(client)
    file = upload(client, [example(policy_holder="DIFFERENT NB PERSON", plan="099", ppt="030")])
    row = preview(client, file)["rows"][0]
    assert row["proposed_action"] == "unchanged" and row["changes"] == {}
    result = commit(client, file)
    assert result.status_code == 200 and result.json()["unchanged"] == 1
    assert saved(client) == before
    another = upload(client, [example(policy_holder="ANOTHER NB PERSON")])
    row = preview(client, another)["rows"][0]
    result = commit(client, another, [{**apply(row), "overrides": {
        "policy_holder": "OVERRIDE", "ppt": "", "fup_date": "01/01/2099", "mobile": "NEW MOBILE",
    }}])
    assert result.status_code == 200, result.text
    after = saved(client)
    assert after["values"]["mobile"] == "NEW MOBILE"
    assert all(after["values"][field] == before["values"][field] for field in PROTECTED)


def test_pending_nb_conflicts_ignore_fields_they_cannot_write(client):
    save_preview(client, commission_upload(client))
    first = upload(client, [example(policy_holder="FIRST NB PERSON")])
    second = upload(client, [example(policy_holder="SECOND NB PERSON")])
    for file in (first, second):
        row = preview(client, file)["rows"][0]
        assert not row["conflicting_import_ids"] and row["proposed_action"] == "update"
    save_preview(client, first)
    row = preview(client, second)["rows"][0]
    assert row["proposed_action"] == "unchanged"
    # A new commission bill still owns these fields even with a pending NB.
    bill = commission_upload(client, [commission_row(premium="004000.00")])
    assert not preview(client, bill)["rows"][0]["conflicting_import_ids"]
    save_preview(client, bill)
    save_preview(client, second)
    assert saved(client)["values"]["base_premium"] == "004000.00"


def test_nonprotected_pending_differences_still_conflict(client):
    save_preview(client, commission_upload(client))
    first = upload(client, [example(mobile="111")])
    second = upload(client, [example(mobile="222")])
    row = preview(client, second)["rows"][0]
    assert row["proposed_action"] == "conflict"
    assert row["conflicting_import_ids"] == [first["import_id"]]


def test_new_and_noncommission_policies_keep_normal_nb_behavior(client):
    assert client.post("/api/v1/policies", json=example()).status_code == 201
    file = upload(client, [example(policy_holder="NEW NB NAME", ppt="030"), example("000000002")])
    rows = preview(client, file)["rows"]
    assert all(not row["preserved_commission_fields"] for row in rows)
    result = save_preview(client, file)
    assert result["inserted"] == result["updated"] == 1
    after = saved(client)
    assert after["values"]["policy_holder"] == "NEW NB NAME" and after["values"]["ppt"] == "030"
    assert after["metadata"]["created_from_commission_bill"] == after["metadata"]["updated_from_commission_bill"] == "no"


def test_commission_change_after_nb_preview_requires_refresh_and_protects_latest_values(client):
    assert client.post("/api/v1/policies", json=example()).status_code == 201
    nb = upload(client, [example(mobile="NB MOBILE")])
    old_row = preview(client, nb)["rows"][0]
    assert not old_row["preserved_commission_fields"]
    save_preview(client, commission_upload(client))
    latest = saved(client)
    assert commit(client, nb, [apply(old_row)]).status_code == 409
    refreshed = preview(client, nb)["rows"][0]
    assert set(refreshed["preserved_commission_fields"]) == PROTECTED
    assert save_preview(client, nb)["updated"] == 1
    assert all(saved(client)["values"][field] == latest["values"][field] for field in PROTECTED)


def test_blank_nonprotected_nb_values_preserve_saved_values(client):
    save_preview(client, commission_upload(client))
    first = upload(client, [example(mobile="SAVED MOBILE", email="saved@example.test")])
    save_preview(client, first)
    next_file = upload(client, [example(mobile="", email="", f_code="F002")])
    save_preview(client, next_file)
    after = saved(client)
    assert after["values"]["mobile"] == "SAVED MOBILE" and after["values"]["email"] == "saved@example.test"
    assert after["values"]["f_code"] == "F002"
