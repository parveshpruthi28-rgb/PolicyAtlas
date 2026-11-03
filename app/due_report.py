"""PDF due statements with policy and family layouts, generated without saving user data."""

import io
import re
from datetime import date, datetime
from functools import lru_cache, partial
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A3, A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    LongTable,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    TableStyle,
)

from app.due_families import due_families
from app.schemas import POLICY_FIELDS

DEFAULT_COLUMNS = "policy_number,policy_holder,plan,fup_date,total_premium,mode,mobile,status"
FAMILY_COLUMNS = "policy_holder,date_of_birth,mobile,policy_number,agent_code,commencement_date,plan,term,sum_assured,mode,fup_date,total_premium"
LABELS = {field: field.replace("_", " ").capitalize() for field in POLICY_FIELDS} | {
    "policy_holder": "Policyholder", "date_of_birth": "DOB", "f_code": "F Code",
    "fup_date": "FUP date", "commencement_date": "Com. date", "agent_code": "Ag. Cd.",
    "sum_assured": "Sum assd.", "total_premium": "Premium", "mode": "Mode", "status": "Record",
}
WEIGHTS = {
    "policy_holder": 2.8, "address": 3.5, "email": 2.5, "nominee": 2,
    "policy_number": 1.55, "mobile": 1.65, "agent_code": 1.6,
    "date_of_birth": 1.45, "commencement_date": 1.45, "fup_date": 1.45,
    "plan": .7, "term": .7, "mode": .7, "status": 1.2,
}
NAVY = colors.HexColor("#17135b")
_FONT_LOCK = Lock()


def report_columns(value: str) -> list[str]:
    columns = value.split(",")
    if any(column not in LABELS for column in columns) or len(columns) != len(set(columns)):
        raise HTTPException(422, "Choose distinct policy columns from the Due List")
    return columns if "policy_number" in columns else ["policy_number", *columns]


def column_groups(columns: list[str], maximum: int = 8) -> list[list[str]]:
    if len(columns) <= maximum:
        return [columns]
    remaining = [column for column in columns if column != "policy_number"]
    return [["policy_number", *remaining[start:start + maximum - 1]]
            for start in range(0, len(remaining), maximum - 1)]


@lru_cache(maxsize=1)
def fonts():
    # Packaged fonts make hosted rendering independent of system-installed fonts.
    with _FONT_LOCK:
        registered = {}
        for family in ("NotoSans", "NotoSansTamil", "NotoSansDevanagari", "NotoSansGurmukhi"):
            for weight in ("Regular", "Bold"):
                name = f"{family}-{weight}"
                font = TTFont(name, str(Path(__file__).with_name("fonts") / f"{name}.ttf"))
                pdfmetrics.registerFont(font)
                registered[name] = font.face.charToGlyph
        return registered


def markup(value: str, bold: bool = False) -> str:
    maps = fonts()
    runs = []
    previous, text = None, ""
    for char in re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "\ufffd", str(value)).replace("\r\n", "\n").replace("\r", "\n"):
        point = ord(char)
        family = ("NotoSansTamil" if 0x0B80 <= point <= 0x0BFF else
                  "NotoSansDevanagari" if 0x0900 <= point <= 0x097F else
                  "NotoSansGurmukhi" if 0x0A00 <= point <= 0x0A7F else "NotoSans")
        name = family + ("-Bold" if bold else "-Regular")
        if point not in maps[name] and char not in "\n\t":
            char = "\ufffd"
        if name != previous and text:
            runs.append(f'<font name="{previous}">{escape(text).replace(chr(10), "<br/>")}</font>')
            text = ""
        previous, text = name, text + char
    if text:
        runs.append(f'<font name="{previous}">{escape(text).replace(chr(10), "<br/>")}</font>')
    return "".join(runs)


def paragraph(value: str, *, bold=False, align=TA_LEFT, size=8.2, color=colors.black):
    return Paragraph(markup(value, bold), ParagraphStyle(
        "report", fontName="NotoSans-" + ("Bold" if bold else "Regular"),
        fontSize=size, leading=size * 1.4, alignment=align, textColor=color,
        shaping=1, splitLongWords=1, spaceBefore=0, spaceAfter=0,
    ))


class PageCountCanvas(Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages = []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        count = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setFont("NotoSans-Bold", 9)
            self.drawRightString(self._pagesize[0] - 30, self._pagesize[1] - 83,
                                 f"Page {self._pageNumber} of {count}")
            Canvas.showPage(self)
        Canvas.save(self)


def scope_text(result, options, view):
    agency = ("No agent code" if options.get("without_agent_code") else
              f"Agent code {options['agent_code']}" if options.get("agent_code") is not None else "All agencies")
    parts = [agency, f"All {result['total']:,} matching policies",
             "Including archived" if options.get("include_archived") else "Unarchived policies"]
    for key, label in (("search", "Search"), ("mode", "Mode"), ("commission_source", "Commission source")):
        if options.get(key):
            parts.append(f"{label}: {options[key]}")
    parts.append(f"{'Families by first matching ' if view == 'family' else 'Sorted by '}{LABELS[options.get('sort_by', 'fup_date')]}, {'descending' if options.get('descending') else 'ascending'}")
    if result.get("unavailable_fup_count"):
        parts.append(f"{result['unavailable_fup_count']} policies with unavailable FUP dates excluded")
    return " | ".join(parts)


def draw_header(canvas, doc, *, result, columns, widths, scope, generated, title):
    width, height = doc.pagesize
    canvas.saveState()
    canvas.setFillColor(NAVY)
    canvas.setFont("Times-Roman", 29)
    canvas.drawCentredString(width / 2, height - 37, title)
    canvas.setFillColor(colors.black)
    canvas.setFont("NotoSans-Bold", 11)
    start = date.fromisoformat(result["date_from"]).strftime("%d/%m/%Y")
    end = date.fromisoformat(result["date_to"]).strftime("%d/%m/%Y")
    canvas.drawCentredString(width / 2, height - 60, f"From {start} To {end}")
    canvas.setFont("NotoSans-Bold", 9)
    canvas.drawString(30, height - 83, "Dated: " + generated)
    _, scope_height = scope.wrap(doc.width, height)
    scope.drawOn(canvas, 30, height - 96 - scope_height)
    top = height - 105 - scope_height
    canvas.setStrokeColor(NAVY)
    canvas.setLineWidth(.45)
    canvas.line(30, top, width - 30, top)
    x = 30
    for field, cell_width in zip(columns, widths, strict=True):
        cell = paragraph(LABELS[field], bold=True, size=8, align=TA_LEFT if field in {"policy_holder", "address"} else TA_CENTER)
        _, cell_height = cell.wrap(cell_width - 8, 40)
        cell.drawOn(canvas, x + 4, top - 5 - cell_height)
        x += cell_width
    canvas.line(30, height - doc.topMargin + 2, width - 30, height - doc.topMargin + 2)
    canvas.restoreState()


def policy_cells(policy, columns, size):
    return [paragraph(
        ("Archived" if policy["metadata"]["deleted_at"] else "Active") if field == "status" else policy["values"][field],
        align=TA_RIGHT if "premium" in field or field == "sum_assured" else
              TA_LEFT if field in {"policy_holder", "address", "nominee", "email"} else TA_CENTER,
        size=size,
    ) for field in columns]


def due_document(result: dict, columns: list[str], options: dict, *, view="policy") -> bytes:
    fonts()
    family_view = view == "family"
    # Separate DOB and mobile columns need the extra width of A3 for readable print.
    pagesize = landscape(A3 if family_view else A4)
    output = io.BytesIO()
    doc = BaseDocTemplate(output, pagesize=pagesize, leftMargin=30, rightMargin=30,
                          topMargin=150, bottomMargin=28, title="Premium Due Statement",
                          author="PolicyAtlas")
    groups = column_groups(columns, maximum=12 if family_view else 8)
    scope = paragraph(scope_text(result, options, view), size=7)
    _, scope_height = scope.wrap(doc.width, pagesize[1])
    doc.topMargin = 143 + scope_height
    frame_height = pagesize[1] - doc.topMargin - doc.bottomMargin
    story = []
    generated = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %B %Y")
    families = due_families(result["items"]) if family_view else []
    for index, fields in enumerate(groups):
        total_weight = sum(WEIGHTS.get(field, 1.5) for field in fields)
        widths = [doc.width * WEIGHTS.get(field, 1.5) / total_weight for field in fields]
        template_id = f"columns-{index}"
        frame = Frame(30, 28, doc.width, frame_height, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        doc.addPageTemplates(PageTemplate(id=template_id, frames=frame, onPage=partial(
            draw_header, result=result, columns=fields, widths=widths, scope=scope, generated=generated,
            title="Premium Due Statement" + (f" - details {index + 1}" if len(groups) > 1 else ""),
        )))
        if index:
            story.extend([NextPageTemplate(template_id), PageBreak()])
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                 ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        if not family_view:
            table = LongTable([policy_cells(policy, fields, 8) for policy in result["items"]],
                              colWidths=widths, splitByRow=1, splitInRow=1,
                              style=TableStyle(style + [("LINEBELOW", (0, 0), (-1, -1), .2, colors.HexColor("#dddddd"))]))
            story.append(table)
            continue
        for family in families:
            code = family["f_code"] or "No F Code"
            heading = (code[:120] + ("..." if len(code) > 120 else "")) + "  |  " + family["name"][:120]
            rows = [[paragraph(heading, bold=True, size=9)] + [""] * (len(fields) - 1)]
            rows.extend(policy_cells(policy, fields, 8.4) for policy in family["policies"])
            phone = "Ph. No.- " + ("; ".join(family["phones"]) or "-")
            address = "Add.- " + ("; ".join(family["addresses"]) or "-")
            missing = family["premium_unavailable_count"]
            amount = family["total_premium"] if missing < family["policy_count"] else "Unavailable"
            if missing:
                address += f"\nSubtotal excludes {missing} blank or invalid premium(s)."
            total = "Total premium: " + amount
            footer = [paragraph(phone, bold=True, size=8.4)] + [""] * (len(fields) - 1)
            spans = [("SPAN", (0, 0), (-1, 0))]
            if len(fields) >= 3:
                footer[1] = paragraph(address, bold=True, size=8.4)
                footer[-1] = paragraph(total, bold=True, size=8.4, align=TA_RIGHT, color=NAVY)
                spans.append(("SPAN", (1, -1), (-2, -1)))
            elif len(fields) == 2:
                footer[0] = paragraph(phone + "\n" + address, bold=True, size=8.4)
                footer[1] = paragraph(total, bold=True, size=8.4, align=TA_RIGHT, color=NAVY)
            else:
                footer[0] = paragraph(phone + "\n" + address + "\n" + total, bold=True, size=8.4)
            rows.append(footer)
            table = LongTable(rows, colWidths=widths, repeatRows=1, splitByRow=1, splitInRow=1,
                              style=TableStyle(style + spans + [("LINEBELOW", (0, -1), (-1, -1), .45, NAVY)]))
            _, table_height = table.wrap(doc.width, frame_height)
            story.append(KeepTogether([table]) if table_height <= frame_height else table)
            story.append(Spacer(1, 4))
    doc.build(story, canvasmaker=PageCountCanvas)
    return output.getvalue()
