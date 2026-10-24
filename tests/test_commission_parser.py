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
        "policy_holder": "SAMPLE PERSON", "plan": "0836", "term": "015",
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


def test_rejects_wrong_report_invalid_dates_and_limits():
    with pytest.raises(ExtractionError, match="Unsupported report"):
        extract_commission(make_pdf([example()]))
    with pytest.raises(ExtractionError, match="Invalid commission date"):
        extract_commission(make_commission_pdf([commission_row(due="31/02/2026")]))
    with pytest.raises(ExtractionError, match="Invalid commission date"):
        extract_commission(make_commission_pdf([commission_row(adjustment="31/02/2026")]))
    data = make_commission_pdf([commission_row(), commission_row("000000002")], per_page=1)
    with pytest.raises(ExtractionError, match="pages"):
        extract_commission(data, max_pages=1)
    with pytest.raises(ExtractionError, match="rows"):
        extract_commission(data, max_rows=1)


def test_real_commission_sample():
    sample = os.environ.get("COMMISSION_SAMPLE_PDF")
    if not sample:
        pytest.skip("Set COMMISSION_SAMPLE_PDF to check the user-provided sample")
    result = extract_commission(Path(sample).read_bytes())
    assert result.controls == {"source_rows": 93, "policies": 87, "premium": "484920.00", "repeated_policies": 3}
    assert len({row["policy_number"] for row in result.rows}) == 87
    assert all(isinstance(value, str) for row in result.rows for value in row.values())
    assert sorted(len(detail["source_rows"]) for detail in result.details if len(detail["source_rows"]) > 1) == [2, 2, 5]
