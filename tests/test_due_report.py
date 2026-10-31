import io
import zipfile

import pytest
from docx import Document
from sqlalchemy import event, insert, text

from app.due_report import column_groups, report_columns
from app.models import Policy, PolicyMetadata
from app.schemas import POLICY_FIELDS
from tests.test_due_list import create

ENDPOINT = "/api/v1/due-list/download"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PERIOD = {"date_from": "2026-10-01", "date_to": "2026-10-31"}


def report(client, **params):
    response = client.get(ENDPOINT, params={**PERIOD, **params})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == MIME
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="PolicyAtlas-Due-List-2026-10-01-to-2026-10-31.docx"'
    )
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        assert "word/document.xml" in archive.namelist()
    return Document(io.BytesIO(response.content))


@pytest.mark.integration
def test_word_report_downloads_every_filtered_policy_beyond_pagination(client, postgres_engine):
    values = [
        {
            "policy_number": f"{index:06d}",
            "fup_date": "03/10/2026",
            "policy_holder": f"Sample {index}",
            "agent_code": "0007",
        }
        for index in range(205)
    ]
    with postgres_engine.begin() as connection:
        connection.execute(insert(Policy), values)
        connection.execute(
            insert(PolicyMetadata), [{"policy_number": row["policy_number"]} for row in values]
        )
    create(client, "OTHER", "04/10/2026", agent_code="OTHER")
    create(client, "NEXT_MONTH", "01/11/2026", agent_code="0007")
    create(client, "NO_DATE", "", agent_code="0007")
    document = report(client, agent_code="0007", limit=1, offset=100)
    table = document.tables[0]
    assert len(table.rows) == 206
    assert [row.cells[0].text for row in table.rows[1:]] == [row["policy_number"] for row in values]
    metadata = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "All 205 matching policies" in metadata
    assert "Agent code 0007" in metadata and "01 Oct 2026" in metadata
    assert "1 policy in the selected filters has blank" in metadata
    assert "OTHER" not in [row.cells[0].text for row in table.rows]
    assert (
        table.rows[0]._tr.trPr.find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tblHeader"
        )
        is not None
    )
    assert document.sections[0].page_width > document.sections[0].page_height


@pytest.mark.integration
def test_word_report_matches_visible_columns_text_filters_archives_and_sorting(
    client, postgres_engine
):
    create(
        client,
        "000001",
        " 03/10/2026 ",
        policy_holder="தமிழ் Sample",
        mode="YLY",
        agent_code="0007",
        total_premium="00123.00",
        address="Hidden address",
    )
    create(
        client,
        "000002",
        "31/10/2026",
        policy_holder="தமிழ் Sample",
        mode="YLY",
        agent_code="0007",
        total_premium="00025.00",
    )
    create(
        client, "000003", "30/10/2026", policy_holder="Other match", mode="MLY", agent_code="0007"
    )
    with postgres_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE policy_metadata SET created_from_commission_bill = 'yes' WHERE policy_number IN ('000001', '000002')"
            )
        )
    assert client.delete("/api/v1/policies/000002?expected_version=1").status_code == 200
    document = report(
        client,
        search="தமிழ்",
        mode="YLY",
        agent_code="0007",
        commission_source="created",
        include_archived=True,
        descending=True,
        columns="policy_number,policy_holder,fup_date,total_premium,status",
    )
    rows = [[cell.text for cell in row.cells] for row in document.tables[0].rows]
    assert rows[0] == ["Policy number", "Policyholder", "FUP date", "Total premium", "Record"]
    assert rows[1] == ["000002", "தமிழ் Sample", "31/10/2026", "00025.00", "Archived"]
    assert rows[2] == ["000001", "தமிழ் Sample", " 03/10/2026 ", "00123.00", "Active"]
    assert "Hidden address" not in " ".join(cell for row in rows for cell in row)
    assert "Commission source: created" in " ".join(
        paragraph.text for paragraph in document.paragraphs
    )
    assert (
        len(
            report(
                client, search="தமிழ்", mode="YLY", agent_code="0007", commission_source="created"
            )
            .tables[0]
            .rows
        )
        == 2
    )


@pytest.mark.integration
def test_report_uses_a_consistent_snapshot_during_concurrent_edit(client, postgres_engine):
    create(client, "000001", "03/10/2026")
    changed = False

    def change_after_scan(connection, cursor, statement, parameters, context, executemany):
        nonlocal changed
        if statement.startswith("SELECT policies.policy_number, policies.fup_date") and not changed:
            changed = True
            with postgres_engine.begin() as writer:
                writer.execute(
                    text(
                        "UPDATE policies SET fup_date = '01/11/2026' WHERE policy_number = '000001'"
                    )
                )

    event.listen(postgres_engine, "after_cursor_execute", change_after_scan)
    try:
        document = report(client)
    finally:
        event.remove(postgres_engine, "after_cursor_execute", change_after_scan)
    assert changed
    assert "03/10/2026" in [cell.text for cell in document.tables[0].rows[1].cells]
    assert client.get("/api/v1/policies/000001").json()["values"]["fup_date"] == "01/11/2026"


@pytest.mark.integration
def test_many_visible_columns_are_complete_and_grouped_into_readable_tables(client):
    create(
        client, "000001", "03/10/2026", address="Line one\nLine two", email="test@example.invalid"
    )
    document = report(client, columns=",".join([*POLICY_FIELDS, "status"]))
    assert len(document.tables) == 3
    assert all(len(table.columns) <= 8 for table in document.tables)
    assert all(table.rows[1].cells[0].text == "000001" for table in document.tables)
    assert len([cell for table in document.tables for cell in table.rows[0].cells]) == 24
    assert any(
        cell.text == "Line one\nLine two"
        for table in document.tables
        for cell in table.rows[1].cells
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "2026-01-01", "date_to": "2026-04-01"},
        {"date_from": "2026-10-31", "date_to": "2026-10-01"},
        {"columns": "password"},
        {"columns": "policy_number,policy_number"},
        {"columns": ""},
        {"agent_code": "0007", "without_agent_code": True},
    ],
)
def test_download_rejects_invalid_ranges_columns_and_agency_filters(client, params):
    assert client.get(ENDPOINT, params={**PERIOD, **params}).status_code == 422


@pytest.mark.integration
def test_download_requires_authentication_and_does_not_generate_an_empty_file(client):
    assert client.get(ENDPOINT, headers={"Authorization": ""}).status_code == 401
    assert client.get(ENDPOINT, params=PERIOD).status_code == 404


def test_column_groups_always_have_a_policy_reference():
    assert report_columns("fup_date,status") == ["policy_number", "fup_date", "status"]
    assert column_groups(["policy_number", "fup_date"]) == [["policy_number", "fup_date"]]
