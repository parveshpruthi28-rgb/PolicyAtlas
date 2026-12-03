import os
from pathlib import Path

import pytest

from app.commission_parser import extract_commission
from app.parser import ExtractionError
from tests.commission_factory import commission_row, make_commission_pdf
from tests.pdf_factory import example, make_pdf


def test_extract_maps_only_detail_fields_preserves_text_and_ignores_summary():
    result = extract_commission(make_commission_pdf([commission_row()]))
    assert result.rows[0] == {
        **dict.fromkeys(result.rows[0], ""), "policy_number": "000000001",
        "policy_holder": "SAMPLE PERSON", "plan": "0836", "ppt": "015",
        "fup_date": "28/08/2026", "commencement_date": "28/06/2018",
        "base_premium": "002283.00", "total_premium": "002283.00",
    }
    assert result.controls == {"source_rows": 1, "policies": 1, "premium": "2283.00", "repeated_policies": 0}
    assert result.details[0]["selected_page"] == 1
    assert result.details[0]["selected_adjustment_date"] == "28/08/2026"
    assert result.details[0]["source_rows"][0]["adjustment_date"] == "28/08/2026"


def test_latest_due_date_across_pages_not_file_order_and_premium_not_summed():
    result = extract_commission(make_commission_pdf([
        commission_row(due="15/01/2027"),
        commission_row("000000002"),
        commission_row(due="15/12/2026"),
        commission_row(due="15/02/2026"),
    ], per_page=2))
    assert len(result.rows) == 2
    assert result.rows[0]["fup_date"] == "15/01/2027"
    assert result.rows[0]["base_premium"] == "002283.00"
    assert len(result.details[0]["source_rows"]) == 3
    assert result.details[0]["selected_serial"] == 1
    assert result.controls["premium"] == "9132.00"
    assert result.details[0]["conflicting_fields"] == []


def test_conflicting_source_values_and_latest_date_ties_require_review():
    result = extract_commission(make_commission_pdf([
        commission_row(), commission_row(name="ANOTHER NAME", premium="00111.00"),
    ]))
    assert result.details[0]["selected_serial"] == 2
    assert set(result.details[0]["conflicting_fields"]) == {"policy_holder", "base_premium", "total_premium"}
    assert any("disagree" in message for message in result.warnings[0])


@pytest.mark.parametrize("option", [{"page_adjustment": 1}, {"total_adjustment": 1}])
def test_rejects_incomplete_or_mismatched_totals(option):
    with pytest.raises(ExtractionError, match="total mismatch"):
        extract_commission(make_commission_pdf([commission_row()], **option))


def test_grand_total_overflow_on_separate_final_page():
    rows = [commission_row(), commission_row("000000002"), commission_row()]
    result = extract_commission(make_commission_pdf(
        rows, per_page=2, separate_grand_total=True, agent_code="LIC0007",
    ))
    assert result.controls == {
        "source_rows": 3, "policies": 2, "premium": "6849.00", "repeated_policies": 1,
    }
    assert {row["agent_code"] for row in result.rows} == {"0007"}
    assert result.details[0]["selected_page"] == 2


@pytest.mark.parametrize("option", [{"page_adjustment": 1}, {"total_adjustment": 1}])
def test_separate_grand_total_still_requires_matching_totals(option):
    with pytest.raises(ExtractionError, match="total mismatch"):
        extract_commission(make_commission_pdf(
            [commission_row()], separate_grand_total=True, **option,
        ))


@pytest.mark.parametrize("extra", [
    "Grand Total Premium : 2,283.00 Commission : 114.15",
    "Unexpected detail content",
    "Page Total Premium : 2,283.00 Commission : 114.15",
    "2 SAMPLE PERSON 000000002 0836-015 28/08/2026 28/06/2018 B033 2283.00 114.15",
])
def test_separate_total_page_does_not_hide_duplicates_or_unrecognized_content(monkeypatch, extra):
    from pdfplumber.page import Page

    original = Page.extract_text

    def text(page, *args, **kwargs):
        extracted = original(page, *args, **kwargs)
        if page.page_number == 2:
            return extracted + "\n" + extra
        return extracted

    monkeypatch.setattr(Page, "extract_text", text)
    with pytest.raises(ExtractionError):
        extract_commission(make_commission_pdf([commission_row()], separate_grand_total=True))


def test_rejects_wrong_report_and_limits():
    with pytest.raises(ExtractionError, match="Unsupported report"):
        extract_commission(make_pdf([example()]))
    data = make_commission_pdf([commission_row(), commission_row("000000002")], per_page=1)
    with pytest.raises(ExtractionError, match="pages"):
        extract_commission(data, max_pages=1)
    with pytest.raises(ExtractionError, match="rows"):
        extract_commission(data, max_rows=1)


@pytest.mark.parametrize(("field", "label", "mapped"), [
    ("due", "DueDt", "fup_date"), ("risk", "Risk Date", "commencement_date"),
    ("adjustment", "Adj.Date", None),
])
def test_impossible_dates_are_retained_with_review_warnings(field, label, mapped):
    result = extract_commission(make_commission_pdf([commission_row(**{field: "31/09/2025"})]))
    if mapped:
        assert result.rows[0][mapped] == "31/09/2025"
        assert result.details[0]["source_rows"][0]["values"][mapped] == "31/09/2025"
    else:
        assert result.details[0]["selected_adjustment_date"] == "31/09/2025"
        assert result.details[0]["source_rows"][0]["adjustment_date"] == "31/09/2025"
    assert any(f"Invalid commission {label} '31/09/2025'" in message for message in result.warnings[0])


def test_grouping_orders_impossible_due_dates_by_printed_year_month_day():
    result = extract_commission(make_commission_pdf([
        commission_row(due="30/09/2025"), commission_row(due="31/09/2025"),
        commission_row("000000002", due="31/09/2025"),
        commission_row("000000002", due="01/10/2025"),
    ]))
    assert result.rows[0]["fup_date"] == "31/09/2025"
    assert result.rows[1]["fup_date"] == "01/10/2025"
    assert result.details[0]["selected_serial"] == 2
    assert result.details[1]["selected_serial"] == 4
    # Warnings from earlier, unselected installments are also visible.
    assert all(any("Invalid commission DueDt" in message for message in warnings) for warnings in result.warnings)


def test_real_commission_sample():
    sample = os.environ.get("COMMISSION_SAMPLE_PDF")
    if not sample:
        pytest.skip("Set COMMISSION_SAMPLE_PDF to check the user-provided sample")
    result = extract_commission(Path(sample).read_bytes())
    assert result.controls == {"source_rows": 93, "policies": 87, "premium": "484920.00", "repeated_policies": 3}
    assert len({row["policy_number"] for row in result.rows}) == 87
    assert all(isinstance(value, str) for row in result.rows for value in row.values())
    assert {row["agent_code"] for row in result.rows} == {"0084213R"}
    assert sorted(len(detail["source_rows"]) for detail in result.details if len(detail["source_rows"]) > 1) == [2, 2, 5]


@pytest.mark.parametrize("raw", ["LIC0084213R", "0084213R", "LIC 0084213R", "0084213RLIC", "0084213R LIC", "lic0084213R"])
def test_header_agent_code_removes_only_optional_lic_and_preserves_leading_zeros(raw):
    result = extract_commission(make_commission_pdf([
        commission_row(), commission_row("000000002"),
    ], per_page=1, agent_code=[raw, None]))
    assert {row["agent_code"] for row in result.rows} == {"0084213R"}
    assert result.details[0]["agent_code_headers"] == [{"page": 1, "raw": raw, "agent_code": "0084213R"}]
    assert all(detail["source_rows"][0]["values"]["agent_code"] == "0084213R" for detail in result.details)


def test_repeated_header_codes_must_agree_after_lic_normalization():
    rows = [commission_row(), commission_row("000000002")]
    result = extract_commission(make_commission_pdf(rows, per_page=1, agent_code=["LIC0084213R", "0084213R"]))
    assert len(result.details[0]["agent_code_headers"]) == 2
    with pytest.raises(ExtractionError, match="conflicting agent codes"):
        extract_commission(make_commission_pdf(rows, per_page=1, agent_code=["LIC0084213R", "LIC0099999R"]))


def test_missing_agent_code_warns_and_unrecognized_header_fails():
    result = extract_commission(make_commission_pdf([commission_row()]))
    assert result.rows[0]["agent_code"] == ""
    assert any("Agent code is missing" in warning for warning in result.warnings[0])
    with pytest.raises(ExtractionError, match="Unrecognized agent code"):
        extract_commission(make_commission_pdf([commission_row()], agent_code="UNKNOWN"))
