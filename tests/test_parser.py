import csv
import os
from pathlib import Path

import pytest

from app.parser import ExtractionError, extract_nb
from tests.pdf_factory import example, make_pdf


def test_preserves_text_and_leading_zeroes():
    result = extract_nb(make_pdf([example()]))
    row = result.rows[0]
    for key in [
        "policy_number",
        "date_of_birth",
        "plan",
        "term",
        "ppt",
        "base_premium",
        "mobile",
        "agent_code",
    ]:
        assert row[key] == example()[key]
    assert all(isinstance(value, str) for value in row.values())


def test_missing_optional_fields_are_warnings():
    result = extract_nb(make_pdf([example(policy_holder="", date_of_birth="")]))
    assert result.rows[0]["policy_holder"] == ""
    assert "Missing in source: date_of_birth" in result.warnings[0]


def test_totals_mismatch_is_rejected():
    with pytest.raises(ExtractionError, match="sum_assured"):
        extract_nb(make_pdf([example()], totals_adjustment=1))


def test_page_and_row_limits():
    with pytest.raises(ExtractionError, match="pages"):
        extract_nb(make_pdf([example()]), max_pages=0)
    with pytest.raises(ExtractionError, match="rows"):
        extract_nb(make_pdf([example(), example("000000002")]), max_rows=1)


def test_unreadable_pdf():
    with pytest.raises(ExtractionError):
        extract_nb(b"%PDF-invalid")


def test_real_sample_matches_previous_csv():
    sample = os.environ.get("SAMPLE_PDF")
    if not sample:
        pytest.skip("Set SAMPLE_PDF for the private sample acceptance check")
    result = extract_nb(Path(sample).read_bytes())
    assert len(result.rows) == 156
    assert result.controls == {
        "policies": 156,
        "sum_assured": 85067500,
        "base_premium": 3295254,
        "total_premium": 3295254,
    }
    csv_path = Path(__file__).resolve().parents[1] / "output" / "nb_policies.csv"
    if csv_path.exists():
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            expected = list(csv.DictReader(stream))
        assert result.rows == expected
    by_number = {row["policy_number"]: row for row in result.rows}
    assert by_number["189640313"]["mobile"] != ""  # Continuation onto page 4.
    assert by_number["189641502"]["mobile"] != ""  # Continuation onto page 5.
    assert by_number["329825760"]["email"] != ""  # Continuation onto page 7.
    assert by_number["189641844"]["policy_holder"] == ""
