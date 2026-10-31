"""Printable Word reports for the currently filtered Due List."""

import io
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from fastapi import HTTPException

from app.schemas import POLICY_FIELDS

DEFAULT_COLUMNS = "policy_number,policy_holder,plan,fup_date,total_premium,mode,mobile,status"
LABELS = {field: field.replace("_", " ").capitalize() for field in POLICY_FIELDS} | {
    "policy_holder": "Policyholder",
    "f_code": "F Code",
    "fup_date": "FUP date",
    "ppt": "Premium paying term",
    "neft": "NEFT",
    "mode": "Payment mode",
    "status": "Record",
}
WEIGHTS = {
    "policy_holder": 2.6,
    "address": 3.5,
    "nominee": 2.1,
    "email": 2.7,
    "policy_number": 1.65,
    "fup_date": 1.5,
    "mode": 1.2,
    "mobile": 1.65,
    "status": 1.1,
}
INVALID_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def report_columns(value: str) -> list[str]:
    columns = value.split(",")
    if any(column not in LABELS for column in columns) or len(columns) != len(set(columns)):
        raise HTTPException(422, "Choose distinct policy columns from the Due List")
    return columns if "policy_number" in columns else ["policy_number", *columns]


def clean_text(value: str) -> str:
    return INVALID_XML.sub("\ufffd", value)


def column_groups(columns: list[str]) -> list[list[str]]:
    if len(columns) <= 8:
        return [columns]
    remaining = [column for column in columns if column != "policy_number"]
    return [
        ["policy_number", *remaining[start : start + 7]] for start in range(0, len(remaining), 7)
    ]


def element(name: str, **attributes):
    node = OxmlElement("w:" + name)
    for key, value in attributes.items():
        node.set(qn("w:" + key), str(value))
    return node


def write_cell(cell, value: str, *, header: bool, field: str, shaded: bool):
    cell.text = clean_text(value)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    props = cell._tc.get_or_add_tcPr()
    props.append(element("shd", fill="DCE6F1" if header else "F5F7FA" if shaded else "FFFFFF"))
    for paragraph in cell.paragraphs:
        paragraph.paragraph_format.space_after = Pt(2)
        paragraph.paragraph_format.space_before = Pt(2)
        paragraph.paragraph_format.line_spacing = 1.1
        if field in {"policy_number", "fup_date", "mode", "status", "plan", "mobile"}:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif "premium" in field or field == "sum_assured":
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for run in paragraph.runs:
            run.bold = header
            run.font.size = Pt(9)


def due_document(result: dict, columns: list[str], options: dict) -> bytes:
    document = Document()
    section = document.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Mm(297), Mm(210)
    section.left_margin = section.right_margin = Mm(15)
    section.top_margin = section.bottom_margin = Mm(16)
    section.header_distance = section.footer_distance = Mm(7)
    for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Header", "Footer"):
        style = document.styles[name]
        style.font.name = "Arial"
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.font.size = Pt(10)
    document.styles["Normal"].paragraph_format.space_after = Pt(6)
    document.styles["Title"].font.size = Pt(22)
    document.styles["Title"].paragraph_format.space_after = Pt(6)
    document.styles["Heading 1"].font.size = Pt(13)
    document.core_properties.author = "PolicyAtlas"
    document.core_properties.title = "Policy register due list"
    document.core_properties.subject = f"FUP dates {result['date_from']} to {result['date_to']}"
    section.header.paragraphs[0].text = "PolicyAtlas"
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run("Page ")
    field = element("fldSimple", instr="PAGE")
    run = element("r")
    text = element("t")
    text.text = "1"
    run.append(text)
    field.append(run)
    footer._p.append(field)

    document.add_paragraph("Policy register due list", "Title")
    start = date.fromisoformat(result["date_from"]).strftime("%d %b %Y")
    end = date.fromisoformat(result["date_to"]).strftime("%d %b %Y")
    included = (
        "The matching policy is included."
        if result["total"] == 1
        else f"All {result['total']:,} matching policies are included."
    )
    document.add_paragraph(f"FUP dates from {start} to {end}, inclusive. {included}")
    scope = (
        "No agent code"
        if options.get("without_agent_code")
        else f"Agent code {options['agent_code']}"
        if options.get("agent_code") is not None
        else "All agencies"
    )
    filters = [
        scope,
        "Including archived policies" if options.get("include_archived") else "Unarchived policies",
    ]
    for key, label in (
        ("search", "Search"),
        ("mode", "Payment mode"),
        ("commission_source", "Commission source"),
    ):
        if options.get(key):
            filters.append(f"{label}: {options[key]}")
    sort = LABELS[options.get("sort_by", "fup_date")]
    filters.append(
        f"Sorted by {sort}, {'descending' if options.get('descending') else 'ascending'}"
    )
    document.add_paragraph(clean_text(" | ".join(filters)))
    generated = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y %H:%M IST")
    document.add_paragraph(f"Generated {generated}")
    if result.get("unavailable_fup_count"):
        count = result["unavailable_fup_count"]
        subject = (
            "1 policy in the selected filters has"
            if count == 1
            else f"{count:,} policies in the selected filters have"
        )
        document.add_paragraph(
            f"{subject} blank or unrecognized FUP dates and {'is' if count == 1 else 'are'} excluded."
        )

    groups = column_groups(columns)
    for index, group in enumerate(groups):
        if len(groups) > 1:
            if index:
                document.add_page_break()
            document.add_heading(f"Policy details {index + 1}", level=1)
            if index == 0:
                document.add_paragraph(
                    "Selected columns are arranged in separate tables for readability. Policy numbers link the same records across tables."
                )
        table = document.add_table(rows=1, cols=len(group))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        props = table._tbl.tblPr
        borders = element("tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            borders.append(element(edge, val="single", sz=4, color="D9D9D9"))
        props.append(borders)
        margins = element("tblCellMar")
        for edge, width in (("top", 60), ("bottom", 60), ("left", 80), ("right", 80)):
            margins.append(element(edge, w=width, type="dxa"))
        props.append(margins)
        total_weight = sum(WEIGHTS.get(column, 1.5) for column in group)
        widths = [Mm(267 * WEIGHTS.get(column, 1.5) / total_weight) for column in group]
        for column, width in zip(table.columns, widths, strict=True):
            column.width = width
        table.rows[0]._tr.get_or_add_trPr().append(element("tblHeader"))
        header_cells = table.rows[0].cells
        for cell, column, width in zip(header_cells, group, widths, strict=True):
            cell.width = width
            write_cell(cell, LABELS[column], header=True, field=column, shaded=False)
        for row_index, policy in enumerate(result["items"]):
            cells = table.add_row().cells
            for cell, column, width in zip(cells, group, widths, strict=True):
                cell.width = width
                value = (
                    ("Archived" if policy["metadata"]["deleted_at"] else "Active")
                    if column == "status"
                    else policy["values"][column]
                )
                write_cell(cell, value, header=False, field=column, shaded=row_index % 2 == 1)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
