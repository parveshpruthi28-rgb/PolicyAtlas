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


def test_blank_and_lowercase_fcodes_do_not_hide_rows_or_change_source_values():
    records = [example("000000001", f_code=""), example("000000002", f_code="f000301")]
    result = extract_nb(make_pdf(records))
    assert len(result.rows) == result.controls["policies"] == 2
    for source, row in zip(records, result.rows, strict=True):
        for field, value in source.items():
            assert row[field] == value


def test_long_contact_line_does_not_become_policy_row_without_fcode():
    source = example(f_code="", address="Unit 12345 " + "Example Avenue " * 8)
    row = extract_nb(make_pdf([source])).rows[0]
    assert row["address"] == source["address"].strip()
    assert row["mobile"] == source["mobile"]


def test_page_and_row_limits():
    with pytest.raises(ExtractionError, match="pages"):
        extract_nb(make_pdf([example()]), max_pages=0)
    with pytest.raises(ExtractionError, match="rows"):
        extract_nb(make_pdf([example(), example("000000002")]), max_rows=1)


def test_unreadable_pdf():
    with pytest.raises(ExtractionError):
        extract_nb(b"%PDF-invalid")


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("issued", ["-", "01/02/2025"])
def test_neft_annotations_do_not_break_or_pollute_contact_fields(wrapped, issued):
    original = example(neft="N", email="sample@example.test", mobile="0000123456")
    row = extract_nb(make_pdf([original], neft_issued=issued, wrap_contacts=wrapped)).rows[0]
    for key in ("address", "email", "mobile", "neft"):
        assert row[key] == original[key]


def test_neft_annotation_text_in_real_contact_values_is_preserved():
    original = example(address="ISSUED ON - Example Street", email="issued@example.test")
    row = extract_nb(make_pdf([original], neft_issued="-")).rows[0]
    assert row["address"] == original["address"]
    assert row["email"] == original["email"]
    assert row["mobile"] == original["mobile"]


def test_new_private_sample_reconciles_contacts_and_cross_page_continuation():
    sample = os.environ.get("NB_CONTACT_SAMPLE_PDF")
    if not sample:
        pytest.skip("Set NB_CONTACT_SAMPLE_PDF for the additional private NB sample")
    result = extract_nb(Path(sample).read_bytes())
    assert len(result.rows) == result.controls["policies"] == 251
    assert all("ISSUED ON" not in row[key] for row in result.rows for key in ("address", "email", "mobile"))
    assert all(isinstance(value, str) for row in result.rows for value in row.values())
    last_on_seven = [row for row in result.rows if row["source_page"] == "7"][-1]
    assert last_on_seven["address"]  # Its continuation starts on page 8.
    assert last_on_seven["email"] == last_on_seven["mobile"] == ""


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
