import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commission_dates import commission_values
from app.commission_parser import PARSER_VERSION, extract_commission
from app.models import Import, ImportRow, Policy
from tests.commission_factory import commission_row, make_commission_pdf
from tests.pdf_factory import example
from tests.test_commission_api import apply, commission_upload, commit, preview


@pytest.mark.parametrize(("mode", "expected"), [
    ("M", "28/09/2026"), ("MLY", "28/09/2026"),
    ("Q", "28/11/2026"), ("QLY", "28/11/2026"),
    ("H", "28/02/2027"), ("HLY", "28/02/2027"),
    ("Y", "28/08/2027"), ("YLY", "28/08/2027"), (" qly ", "28/11/2026"),
])
def test_mode_intervals_are_added_to_due_date_not_adj_or_saved_fup(mode, expected):
    values = example(fup_date="28/08/2026")
    policy = Policy(**example(mode=mode, fup_date="28/01/2020"))
    result, warnings, calculation = commission_values(values, {"selected_adjustment_date": "01/10/2026"}, policy)
    assert result["fup_date"] == calculation["effective_fup_date"] == expected
    assert values["fup_date"] == "28/08/2026"  # Source remains unchanged.
    assert not warnings


@pytest.mark.parametrize(("due", "mode", "expected"), [
    ("31/01/2026", "M", "28/02/2026"), ("31/01/2024", "M", "29/02/2024"),
    ("29/02/2024", "Y", "28/02/2025"), ("31/08/2026", "H", "28/02/2027"),
    ("30/11/2026", "Q", "28/02/2027"), ("31/12/2026", "M", "31/01/2027"),
])
def test_calendar_intervals_clamp_to_last_day_of_target_month(due, mode, expected):
    policy = Policy(**example(mode=mode, fup_date=""))
    values, _, _ = commission_values(example(fup_date=due), {"selected_adjustment_date": due}, policy)
    assert values["fup_date"] == expected


@pytest.mark.parametrize(("due", "adjustment"), [
    ("31/09/2025", "01/10/2025"), ("30/09/2025", "31/09/2025"),
])
def test_invalid_commission_dates_preserve_saved_fup_without_normalizing(due, adjustment):
    source = example(fup_date=due)
    policy = Policy(**example(mode="M", fup_date="01/01/2026"))
    values, warnings, calculation = commission_values(source, {"selected_adjustment_date": adjustment}, policy)
    assert values["fup_date"] == "01/01/2026"
    assert source["fup_date"] == calculation["source_due_date"] == due
    assert calculation["adjustment_date"] == adjustment
    assert any("FUP is unchanged" in warning for warning in warnings)


@pytest.mark.integration
@pytest.mark.parametrize(("saved", "expected"), [
    ("", "28/09/2026"), (" \t", "28/09/2026"),
    ("27/08/2026", "27/09/2026"), ("31/12/2025", "30/09/2026"),
    ("28/08/2026", "28/09/2026"), ("29/08/2026", "29/09/2026"),
    ("28/09/2026", "28/09/2026"), ("01/09/2026", "01/09/2026"),
    ("2026-09-01", "2026-09-01"), ("01/01/2027", "01/01/2027"),
    ("2026-08-28", "28/09/2026"), ("2026-08-27", "27/09/2026"),
    ("N/A", "N/A"), ("31/09/2025", "31/09/2025"),
])
def test_commission_fup_only_updates_when_saved_date_is_before_calculated_fup(client, saved, expected):
    assert client.post("/api/v1/policies", json=example(mode="M", fup_date=saved)).status_code == 201
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == expected
    assert ("fup_date" in row["changes"]) == (saved != expected)
    calculation = row["source_details"]["fup_calculation"]
    assert calculation["source_due_date"] == "28/08/2026"
    assert calculation["effective_fup_date"] == expected
    if saved in {"N/A", "31/09/2025"}:
        assert any("correct it manually" in message for message in row["warnings"])
    elif saved == expected:
        assert "equal to or later" in calculation["reason"]
    assert commit(client, file, [apply(row)]).json()["updated"] == 1
    policy = client.get("/api/v1/policies/000000001").json()
    assert policy["values"]["fup_date"] == expected
    assert policy["values"]["policy_holder"] == "SAMPLE PERSON"
    assert policy["values"]["base_premium"] == "002283.00"
    history = client.get("/api/v1/policies/000000001/history").json()["items"][0]
    assert history["action"] == "commission_update"
    assert history["after"]["fup_date"] == expected


@pytest.mark.integration
def test_commission_fup_change_after_preview_requires_refresh_and_recalculates(client):
    client.post("/api/v1/policies", json=example(mode="M", fup_date="01/01/2026"))
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == "01/09/2026"
    assert client.patch("/api/v1/policies/000000001", json={
        "expected_version": 1, "values": {"fup_date": "29/08/2026"},
    }).status_code == 200
    assert commit(client, file, [apply(row)]).status_code == 409
    refreshed = preview(client, file)["rows"][0]
    assert refreshed["values"]["fup_date"] == "29/09/2026"
    assert "fup_date" in refreshed["changes"]
    assert commit(client, file, [apply(refreshed)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == "29/09/2026"


@pytest.mark.integration
@pytest.mark.parametrize("field", ["due", "risk", "adjustment"])
@pytest.mark.parametrize("existing", [False, True])
def test_impossible_source_dates_upload_preview_and_commit(client, field, existing):
    if existing:
        assert client.post("/api/v1/policies", json=example(mode="M", fup_date="01/01/2026")).status_code == 201
    file = commission_upload(client, [commission_row(**{field: "31/09/2025"})])
    assert file["status"] == "processed"
    row = preview(client, file)["rows"][0]
    assert any("31/09/2025" in warning for warning in row["warnings"])
    expected_fup = ("01/09/2026" if field == "risk" else "01/01/2026") if existing else ""
    assert row["values"]["fup_date"] == expected_fup
    raw = row["source_details"]["source_rows"][0]
    if field == "adjustment":
        assert raw["adjustment_date"] == "31/09/2025"
    else:
        assert raw["values"]["fup_date" if field == "due" else "commencement_date"] == "31/09/2025"
    assert commit(client, file, [apply(row)]).status_code == 200
    saved = client.get("/api/v1/policies/000000001").json()["values"]
    assert saved["fup_date"] == expected_fup
    assert saved["policy_holder"] == "SAMPLE PERSON"
    assert saved["base_premium"] == "002283.00"
    if field == "risk":
        assert saved["commencement_date"] == "31/09/2025"


@pytest.mark.parametrize("adjustment", ["", "-", "—"])
def test_parser_retains_blank_adj_date_without_rejecting_pdf(adjustment):
    result = extract_commission(make_commission_pdf([commission_row(adjustment=adjustment)]))
    assert result.details[0]["selected_adjustment_date"] == ""
    assert result.details[0]["source_rows"][0]["adjustment_date"] == ""
    assert result.rows[0]["fup_date"] == "28/08/2026"


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["M", "MLY", "Q", "QLY", "H", "HLY", "Y", "YLY"])
def test_preview_commit_audit_and_raw_source_agree(client, postgres_engine, mode):
    original = example(mode=mode, fup_date="01/01/2026")
    assert client.post("/api/v1/policies", json=original).status_code == 201
    file = commission_upload(client, [commission_row(adjustment="02/09/2026")])
    row = preview(client, file)["rows"][0]
    months = {"M": 1, "MLY": 1, "Q": 3, "QLY": 3, "H": 6, "HLY": 6, "Y": 12, "YLY": 12}[mode]
    expected = {1: "01/09/2026", 3: "01/11/2026", 6: "01/02/2027", 12: "01/08/2027"}[months]
    assert row["values"]["fup_date"] == expected
    assert row["changes"]["fup_date"] == {"current": "01/01/2026", "incoming": expected}
    assert row["source_details"]["fup_calculation"]["adjustment_date"] == "02/09/2026"
    assert row["source_details"]["source_rows"][0]["values"]["fup_date"] == "28/08/2026"
    with Session(postgres_engine) as session:
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file["import_id"]))
        assert raw.values["fup_date"] == "28/08/2026"
    assert commit(client, file, [apply(row)]).status_code == 200
    saved = client.get("/api/v1/policies/000000001").json()
    assert saved["values"]["fup_date"] == expected
    assert saved["values"]["mode"] == mode
    assert saved["values"]["mobile"] == original["mobile"]
    history = client.get("/api/v1/policies/000000001/history").json()["items"]
    assert history[0]["after"]["fup_date"] == expected
    # Idempotent retry does not advance a second time.
    assert commit(client, file, [apply(row)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == expected
    # A distinct PDF for the same installment also resolves from raw DueDt.
    repeated = commission_upload(client, [commission_row(adjustment="02/09/2026", cbo="OTHER")])
    assert preview(client, repeated)["counts"] == {"unchanged": 1}
    assert commit(client, repeated).json()["unchanged"] == 1
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == expected


@pytest.mark.integration
@pytest.mark.parametrize("adjustment", ["", "28/08/2026"])
def test_new_policy_without_mode_leaves_fup_blank_with_or_without_adj_date(client, adjustment):
    file = commission_upload(client, [commission_row(adjustment=adjustment)])
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == ""
    assert row["source_details"]["fup_calculation"]["source_due_date"] == "28/08/2026"
    assert any("no saved payment mode" in warning for warning in row["warnings"])
    assert commit(client, file).json()["inserted"] == 1
    policy = client.get("/api/v1/policies/000000001").json()
    assert policy["values"]["fup_date"] == ""
    assert policy["values"]["mode"] == ""


@pytest.mark.integration
@pytest.mark.parametrize(("mode", "adjustment", "warning"), [
    ("M", "", None), ("", "28/08/2026", "unsupported"),
    ("SINGLE", "28/08/2026", "unsupported"), ("UNKNOWN", "28/08/2026", "unsupported"),
])
def test_unchanged_fup_does_not_block_other_commission_updates(client, mode, adjustment, warning):
    client.post("/api/v1/policies", json=example(mode=mode, fup_date="01/01/2028"))
    file = commission_upload(client, [commission_row(adjustment=adjustment)])
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == "01/01/2028"
    assert "fup_date" not in row["changes"]
    assert not any("older than" in message for message in row["warnings"])
    if warning:
        assert any(warning in message for message in row["warnings"])
    assert commit(client, file, [apply(row)]).status_code == 200
    saved = client.get("/api/v1/policies/000000001").json()["values"]
    assert saved["fup_date"] == "01/01/2028"
    assert saved["policy_holder"] == "SAMPLE PERSON" and saved["base_premium"] == "002283.00"


@pytest.mark.integration
def test_selected_latest_row_controls_adj_gate_not_an_earlier_adjusted_row(client):
    client.post("/api/v1/policies", json=example(mode="Q", fup_date="01/01/2026"))
    file = commission_upload(client, [
        commission_row(due="28/07/2026", adjustment="28/08/2026"),
        commission_row(due="28/08/2026", adjustment=""),
    ])
    row = preview(client, file)["rows"][0]
    assert row["source_details"]["selected_serial"] == 2
    assert row["source_details"]["selected_adjustment_date"] == ""
    assert row["values"]["fup_date"] == "01/01/2026"
    assert commit(client, file, [apply(row)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == "01/01/2026"


@pytest.mark.integration
def test_changed_payment_mode_requires_refresh_and_recalculation(client):
    client.post("/api/v1/policies", json=example(mode="M"))
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == "03/09/2026"
    assert client.patch("/api/v1/policies/000000001", json={"expected_version": 1, "values": {"mode": "Y"}}).status_code == 200
    assert commit(client, file, [apply(row)]).status_code == 409
    refreshed = preview(client, file)["rows"][0]
    assert refreshed["values"]["fup_date"] == "03/08/2027"
    assert commit(client, file, [apply(refreshed)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == "03/08/2027"


@pytest.mark.integration
def test_fup_override_cannot_bypass_adj_gate(client):
    client.post("/api/v1/policies", json=example(mode="M"))
    file = commission_upload(client, [commission_row(adjustment="")])
    row = preview(client, file)["rows"][0]
    result = commit(client, file, [{**apply(row), "overrides": {"fup_date": "01/01/2030"}}])
    assert result.status_code == 422
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == "03/04/2026"


@pytest.mark.integration
def test_old_import_preserves_fup_and_same_pdf_gets_a_current_preview(client, postgres_engine):
    client.post("/api/v1/policies", json=example(mode="M"))
    data = make_commission_pdf([commission_row()])
    old = commission_upload(client, data=data)
    with Session(postgres_engine) as session:
        session.get(Import, old["import_id"]).parser_version = "agency-commission-v1"
        row = session.scalar(select(ImportRow).where(ImportRow.import_id == old["import_id"]))
        row.source_details = {"selected_serial": 1, "selected_page": 1, "source_rows": [], "conflicting_fields": []}
        session.commit()
    old_row = preview(client, old)["rows"][0]
    assert old_row["values"]["fup_date"] == "03/04/2026"
    assert any("older import" in message for message in old_row["warnings"])
    assert commit(client, old, [apply(old_row)]).status_code == 200
    new = commission_upload(client, data=data)
    assert new["status"] == "processed" and new["import_id"] != old["import_id"]
    assert preview(client, new)["parser_version"] == PARSER_VERSION
    assert preview(client, new)["rows"][0]["values"]["fup_date"] == "03/09/2026"
    retry = commission_upload(client, data=data)
    assert retry["status"] == "duplicate" and retry["import_id"] == new["import_id"]


@pytest.mark.integration
def test_effective_fup_comparison_avoids_false_conflicts_between_pending_bills(client):
    # All mapped values except calculated FUP already match the saved policy.
    client.post("/api/v1/policies", json=example(
        policy_holder="SAMPLE PERSON", plan="0836", term="099", ppt="015", mode="M",
        commencement_date="28/06/2018", base_premium="002283.00", total_premium="002283.00",
        fup_date="28/09/2026",
    ))
    commission_upload(client, [commission_row(cbo="FIRST")])
    second = commission_upload(client, [commission_row(cbo="SECOND")])
    row = preview(client, second)["rows"][0]
    assert row["proposed_action"] == "unchanged" and not row["conflicting_import_ids"]
    assert commit(client, second).json()["unchanged"] == 1


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["", " \t", "UNKNOWN"])
@pytest.mark.parametrize("saved_fup", ["", "01/01/2028"])
def test_missing_or_unsupported_mode_never_copies_due_date_into_existing_fup(client, mode, saved_fup):
    client.post("/api/v1/policies", json=example(mode=mode, fup_date=saved_fup))
    file = commission_upload(client, [commission_row(due="28/08/2026", adjustment="02/09/2026")])
    row = preview(client, file)["rows"][0]
    assert row["values"]["fup_date"] == saved_fup
    assert "fup_date" not in row["changes"]
    assert commit(client, file, [apply(row)]).status_code == 200
    assert client.get("/api/v1/policies/000000001").json()["values"]["fup_date"] == saved_fup


@pytest.mark.integration
def test_commission_after_fpr_advances_equal_due_by_payment_interval(client):
    from tests.fpr_factory import make_fpr
    from tests.test_fpr import upload_fpr

    first = commission_upload(client, [commission_row("000123456", due="15/10/2026", adjustment="20/10/2026")])
    assert commit(client, first).status_code == 200
    created = client.get("/api/v1/policies/000123456").json()
    assert created["values"]["mode"] == created["values"]["fup_date"] == ""
    fpr = upload_fpr(client, data=make_fpr(mode="Monthly", due="11/2026"))
    row = preview(client, fpr)["rows"][0]
    assert commit(client, fpr, [apply(row)]).status_code == 200
    filled = client.get("/api/v1/policies/000123456").json()
    assert filled["values"]["mode"] == "M" and filled["values"]["fup_date"] == "15/11/2026"
    later = commission_upload(client, [commission_row("000123456", due="15/11/2026", adjustment="20/11/2026")])
    row = preview(client, later)["rows"][0]
    assert row["values"]["fup_date"] == "15/12/2026"
    assert commit(client, later, [apply(row)]).status_code == 200
    next_bill = commission_upload(client, [commission_row("000123456", due="15/12/2026", adjustment="20/12/2026")])
    row = preview(client, next_bill)["rows"][0]
    assert row["values"]["fup_date"] == "15/01/2027"
    assert commit(client, next_bill, [apply(row)]).status_code == 200
    saved = client.get("/api/v1/policies/000123456").json()
    assert saved["values"]["fup_date"] == "15/01/2027"
    assert saved["fc_code"] == created["fc_code"]


@pytest.mark.parametrize(("due", "saved", "expected"), [
    ("15/06/2026", "10/08/2026", "10/09/2026"),
    ("15/06/2026", "01/09/2026", "01/09/2026"),
    ("15/06/2026", "30/09/2026", "30/09/2026"),
    ("15/11/2026", "31/12/2026", "28/02/2027"),
    ("15/11/2023", "31/12/2023", "29/02/2024"),
    ("15/10/2026", "10/12/2026", "10/01/2027"),
])
def test_month_year_comparison_preserves_day_and_clamps_month_end(due, saved, expected):
    policy = Policy(**example(mode="Q", fup_date=saved))
    result, _, _ = commission_values(
        example(fup_date=due), {"selected_adjustment_date": due}, policy,
    )
    assert result["fup_date"] == expected
