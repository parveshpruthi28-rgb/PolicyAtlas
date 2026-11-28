import io

import pdfplumber
import pytest
from sqlalchemy import event, insert, text

from app.due_report import (
    DEFAULT_COLUMNS,
    FAMILY_COLUMNS,
    column_groups,
    due_document,
    markup,
    report_columns,
)
from app.models import Policy, PolicyMetadata
from app.schemas import POLICY_FIELDS, PolicyValues
from tests.test_due_list import create

ENDPOINT = "/api/v1/due-list/download"
PERIOD = {"date_from": "2026-10-01", "date_to": "2026-10-31"}


def report(client, **params):
    response = client.get(ENDPOINT, params={**PERIOD, **params})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == 'attachment; filename="PolicyAtlas-Due-List-2026-10-01-to-2026-10-31.pdf"'
    assert response.content.startswith(b"%PDF-")
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        return [page.extract_text() or "" for page in pdf.pages]


@pytest.mark.integration
def test_pdf_downloads_every_filtered_policy_beyond_pagination(client, postgres_engine):
    values = [{"policy_number": f"{index:06d}", "fup_date": "03/10/2026",
               "policy_holder": f"Sample {index}", "agent_code": "0007"} for index in range(205)]
    with postgres_engine.begin() as connection:
        connection.execute(insert(Policy), values)
        connection.execute(insert(PolicyMetadata), [{"policy_number": row["policy_number"]} for row in values])
    create(client, "OTHER", "04/10/2026", agent_code="OTHER")
    create(client, "NEXT_MONTH", "01/11/2026", agent_code="0007")
    create(client, "NO_DATE", "", agent_code="0007")
    pages = report(client, agent_code="0007", limit=1, offset=100)
    assert len(pages) > 1
    rows = [word for page in pages for word in page.split() if word.isdigit() and len(word) == 6]
    assert rows == [row["policy_number"] for row in values]
    assert "All 205 matching policies" in pages[0] and "Agent code 0007" in pages[0]
    assert "1 policies with unavailable FUP dates excluded" in pages[0]
    for index, page in enumerate(pages, 1):
        assert f"Page {index} of {len(pages)}" in page
        assert "Policy No." in page
        assert "Total policies: 205" in page
        assert ("Premium Due Statement" in page) == (index == 1)
    assert "NEXT_MONTH" not in "\n".join(pages)


@pytest.mark.integration
def test_pdf_matches_columns_filters_archives_and_sorting(client, postgres_engine, monkeypatch):
    from datetime import date

    monkeypatch.setattr("app.policy_status.current_date", lambda: date(2026, 11, 9))
    for number, fup, premium in [("000001", " 03/10/2026 ", "00123.00"), ("000002", "31/10/2026", "00025.00")]:
        create(client, number, fup, policy_holder="தமிழ் Sample", mode="YLY", agent_code="0007",
               total_premium=premium, address="Hidden address")
    create(client, "000003", "30/10/2026", policy_holder="Other match", mode="MLY", agent_code="0007")
    with postgres_engine.begin() as connection:
        connection.execute(text("UPDATE policy_metadata SET created_from_commission_bill = 'yes' WHERE policy_number IN ('000001', '000002')"))
    assert client.delete("/api/v1/policies/000002?expected_version=1").status_code == 200
    pages = report(client, search="தமிழ்", mode="YLY", agent_code="0007", commission_source="created",
                   include_archived=True, descending=True, columns="policy_number,policy_holder,fup_date,total_premium,status")
    content = "\n".join(pages)
    assert content.index("000002") < content.index("000001")
    assert "00025.00" in content and "00123.00" in content and "Active" not in content
    assert "Hidden address" not in content and "Other match" not in content
    assert "Commission source: created" in content
    assert "NotoSansTamil" in markup("தமிழ் Sample")
    assert "தமிழ்" in markup("தமிழ் Sample")
    assert "000002" not in "\n".join(report(client, search="தமிழ்", mode="YLY", agent_code="0007", commission_source="created"))


@pytest.mark.integration
def test_report_uses_a_consistent_snapshot_during_concurrent_edit(client, postgres_engine):
    create(client, "000001", "03/10/2026")
    changed = False

    def change_after_scan(connection, cursor, statement, parameters, context, executemany):
        nonlocal changed
        if statement.startswith("SELECT policies.policy_number, policies.fup_date") and not changed:
            changed = True
            with postgres_engine.begin() as writer:
                writer.execute(text("UPDATE policies SET fup_date = '01/11/2026' WHERE policy_number = '000001'"))

    event.listen(postgres_engine, "after_cursor_execute", change_after_scan)
    try:
        content = "\n".join(report(client))
    finally:
        event.remove(postgres_engine, "after_cursor_execute", change_after_scan)
    assert changed and "03/10/2026" in content
    assert client.get("/api/v1/policies/000001").json()["values"]["fup_date"] == "01/11/2026"


@pytest.mark.integration
def test_many_selected_columns_are_complete_on_one_wide_sheet(client):
    create(client, "000001", "03/10/2026", address="Line one\nLine two", email="test@example.invalid")
    pages = report(client, columns=",".join([*POLICY_FIELDS, "status"]))
    assert len(pages) == 1
    assert all("000001" in page and "Policy No." in page for page in pages)
    assert "Line one" in "\n".join(pages) and "Line two" in "\n".join(pages)
    assert "test@example.invalid" in "\n".join(pages)


@pytest.mark.integration
def test_family_pdf_uses_separate_default_columns_and_only_matching_premiums(client):
    create(client, "DUE001", "03/10/2026", family="FC001", policy_holder="Alice Sample",
           date_of_birth="01/02/1990", mobile="0012345678", address="12 Sample Road",
           agent_code="0007", total_premium="00100.00", commencement_date="01/04/2025", plan="934", term="24", sum_assured="150000", mode="YLY")
    create(client, "DUE002", "05/10/2026", family="FC001", policy_holder="Bob Sample",
           mobile="0098765432", agent_code="0007", total_premium="25.25")
    create(client, "FUTURE", "01/11/2026", family="FC001", policy_holder="Excluded Future", agent_code="0007", total_premium="9000")
    create(client, "AGENCY", "04/10/2026", family="FC001", policy_holder="Excluded Agency", agent_code="B02", total_premium="8000")
    content = "\n".join(report(client, view="family", agent_code="0007"))
    for label in ["Name of Policy Holder", "DOB", "Policy No.", "Ag. Cd.", "Com. date", "Plan", "Term", "Sum assd.", "Mode", "FUP date", "Premium"]:
        assert label in content
    for expected in ["FC001", "Alice Sample", "Bob Sample", "01/02/1990", "0012345678", "12 Sample Road", "00100.00", "125.25"]:
        assert expected in content
    assert content.count("0012345678") == 1
    assert content.count("0098765432") == 1
    assert "Alice Sample (01/02/1990)" in content
    assert "Excluded Future" not in content and "Excluded Agency" not in content
    assert "9000" not in content and "8000" not in content


@pytest.mark.integration
@pytest.mark.parametrize("params", [
    {"date_from": "2026-01-01", "date_to": "2026-04-01"},
    {"date_from": "2026-10-31", "date_to": "2026-10-01"},
    {"columns": "password"}, {"columns": "policy_number,policy_number"}, {"columns": ""},
    {"agent_code": "0007", "without_agent_code": True}, {"view": "unknown"},
])
def test_download_rejects_invalid_parameters(client, params):
    assert client.get(ENDPOINT, params={**PERIOD, **params}).status_code == 422


@pytest.mark.integration
def test_download_requires_authentication_and_does_not_generate_an_empty_file(client):
    assert client.get(ENDPOINT, headers={"Authorization": ""}).status_code == 401
    assert client.get(ENDPOINT, params=PERIOD).status_code == 404


def test_column_groups_always_have_a_policy_reference():
    assert report_columns("fup_date,status") == ["policy_number", "fup_date"]
    assert column_groups(["policy_number", "fup_date"]) == [["policy_number", "fup_date"]]
    assert column_groups(report_columns(FAMILY_COLUMNS), 12) == [FAMILY_COLUMNS.split(",")]
    assert "policy_number" in report_columns(DEFAULT_COLUMNS)


def test_large_family_repeats_heading_and_wraps_long_cells_without_losing_policies():
    items = [{"fc_code": "FC001", "values": PolicyValues(policy_number=f"P{i:03d}", f_code="F-LARGE", policy_holder="Long family member", fup_date="03/10/2026", total_premium="1", address="Long address " * 60).model_dump(), "metadata": {"deleted_at": None}} for i in range(90)]
    data = due_document({**PERIOD, "items": items, "total": len(items)}, report_columns(FAMILY_COLUMNS), {}, view="family")
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = [page.extract_text() for page in pdf.pages]
    content = "\n".join(pages)
    assert len(pages) > 1
    assert all("FC001" in page and "Name of Policy Holder" in page for page in pages)
    assert all(f"P{i:03d}" in content for i in range(90))
    assert "90.00" in content


@pytest.mark.parametrize("view,columns", [("policy", DEFAULT_COLUMNS), ("family", FAMILY_COLUMNS)])
def test_portrait_layout_has_larger_text_one_title_and_unique_total_counts(view, columns):
    items = [{"fc_code": f"FC{i // 3 + 1:03d}", "values": PolicyValues(policy_number=f"000{i:03d}", f_code=f"F{i // 3}",
                                    policy_holder=f"Family member {i}", fup_date="03/10/2026",
                                    mobile="0012345678", total_premium="00100.00").model_dump(),
              "metadata": {"deleted_at": None}} for i in range(100)]
    data = due_document({**PERIOD, "items": items, "total": len(items)}, report_columns(columns), {}, view=view)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert len(pdf.pages) > 1
        pages = [page.extract_text() or "" for page in pdf.pages]
        assert sum(page.count("Premium Due Statement") for page in pages) == 1
        for page, content in zip(pdf.pages, pages, strict=True):
            assert page.width == pytest.approx(595.28, abs=.1)
            assert page.height == pytest.approx(841.89, abs=.1)
            assert "Total policies: 100" in content
            if view == "family":
                assert "Total families: 34" in content
            assert all(10 <= char["x0"] <= char["x1"] <= page.width - 10
                       for char in page.chars if char["text"].strip())
        numbers = [char for page in pdf.pages for char in page.chars if char["text"].isdigit()]
        assert any(char["size"] == pytest.approx(8, abs=.05) for char in numbers)
        assert "000000" in pages[0]
        assert "000099" in "\n".join(pages)
        if view == "family":
            assert "Details" not in "\n".join(pages)
            assert all("\n".join(pages).count(item["values"]["policy_number"]) == 1 for item in items)
        # Continuation pages reclaim the title/filter area for actual records.
        body_top = min(char["top"] for char in pdf.pages[1].chars if char["text"].isdigit() and char["top"] > 40)
        assert body_top < 110


@pytest.mark.parametrize("view", ["policy", "family"])
def test_all_columns_expand_page_and_keep_each_policy_on_one_complete_row(view):
    columns = report_columns(",".join([*POLICY_FIELDS, "status"]))
    items = [{"fc_code": "FC001", "values": PolicyValues(policy_number=f"WIDE{i:04d}", f_code="F-WIDE",
                                    policy_holder=f"Member {i}", date_of_birth="01/02/1990",
                                    mobile="0012345678", agent_code="0007", plan="936",
                                    term="25", sum_assured="800000", total_premium="003100.00",
                                    commencement_date="01/04/2025", fup_date="03/10/2026",
                                    address="Line one\nLine two", email="test@example.invalid").model_dump(),
              "metadata": {"deleted_at": None}} for i in range(80)]
    data = due_document({**PERIOD, "items": items, "total": len(items)}, columns, {}, view=view)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        content = "\n".join(page.extract_text() or "" for page in pdf.pages)
        assert len(pdf.pages) > 1
        assert "Details" not in content
        assert content.count("Premium Due Statement") == 1
        for page in pdf.pages:
            assert page.width >= 1190
            assert "Total policies: 80" in (page.extract_text() or "")
            assert all(10 <= char["x0"] <= char["x1"] <= page.width - 10
                       for char in page.chars if char["text"].strip())
            for word in page.extract_words():
                if word["text"].startswith("WIDE"):
                    row = page.crop((20, word["top"] - 1, page.width - 20, word["bottom"] + 1)).extract_text()
                    for expected in (word["text"], "01/02/1990", "936", "800000", "003100.00"):
                        assert expected in row
        assert all(content.count(item["values"]["policy_number"]) == 1 for item in items)
        assert "test@example.invalid" in content
        assert "0012345678" in content


def test_policy_default_contacts_stay_on_same_page_as_the_policy():
    items = [{"fc_code": f"FC{i:03d}", "values": PolicyValues(policy_number=f"REF{i:04d}",
              policy_holder="Sample policyholder", fup_date="03/10/2026", total_premium="1234",
              address=f"ADDRESS{i:04d} " + "Sample road " * 12, mobile=f"991234{i:04d}").model_dump(),
              "metadata": {}} for i in range(70)]
    data = due_document({**PERIOD, "items": items, "total": len(items)}, report_columns(DEFAULT_COLUMNS), {})
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
        assert len(pages) > 1
        for index, item in enumerate(items):
            matching = [page for page in pages if item["values"]["policy_number"] in page]
            assert len(matching) == 1
            assert f"ADDRESS{index:04d}" in matching[0]
            assert item["values"]["mobile"] in matching[0]
        assert all("Status" not in page and "Details" not in page for page in pages)


def test_exceptionally_tall_policy_contact_extends_page_instead_of_splitting():
    item = {"fc_code": "FC001", "values": PolicyValues(policy_number="TALL001", policy_holder="Sample",
            address="LONG CONTACT " * 400, mobile="9912345678").model_dump(), "metadata": {}}
    data = due_document({**PERIOD, "items": [item], "total": 1}, report_columns("policy_number,policy_holder,address,mobile"), {})
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert len(pdf.pages) == 1
        assert pdf.pages[0].height > 841.89
        assert "TALL001" in pdf.pages[0].extract_text()
        assert "9912345678" in pdf.pages[0].extract_text()
