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
from reportlab.lib.pagesizes import A2, A3, A4, landscape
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

DEFAULT_COLUMNS = "fc_code,policy_holder,policy_number,total_premium,commencement_date,plan,term,sum_assured,mode,fup_date,agent_code,address,mobile"
FAMILY_COLUMNS = "policy_holder,date_of_birth,policy_number,agent_code,commencement_date,plan,term,sum_assured,mode,fup_date,total_premium"
LABELS = {field: field.replace("_", " ").capitalize() for field in POLICY_FIELDS} | {
    "policy_holder_dob": "Name of Policy Holder / DOB", "policy_holder": "Name of Policy Holder", "policy_number": "Policy No.", "date_of_birth": "DOB", "f_code": "Imported F Code", "fc_code": "FC Code",
    "fup_date": "FUP date", "commencement_date": "Com. date", "agent_code": "Ag. Cd.",
    "sum_assured": "Sum assd.", "total_premium": "Premium", "mode": "Mode", "status": "Status",
}
WEIGHTS = {
    "policy_holder_dob": 2.8, "policy_holder": 2.8, "address": 3.5, "email": 2.5, "nominee": 2,
    "policy_number": 1.55, "mobile": 1.65, "agent_code": 1.6,
    "date_of_birth": 1.45, "commencement_date": 1.45, "fup_date": 1.45,
    "plan": .7, "term": .7, "mode": .7, "status": 1.2,
}
MIN_WIDTHS = {
    "policy_holder_dob": 168, "fc_code": 36, "policy_number": 65, "policy_holder": 128, "mobile": 58, "agent_code": 55,
    "date_of_birth": 54, "commencement_date": 50, "fup_date": 50,
    "plan": 23, "term": 26, "mode": 28, "sum_assured": 60, "total_premium": 45,
    "address": 140, "email": 130, "nominee": 110,
}
MARGIN = 12
CELL_PADDING = 2
BODY_SIZE = 8
HEADER_SIZE = 7.5
NAVY = colors.HexColor("#000080")
_FONT_LOCK = Lock()


def report_columns(value: str) -> list[str]:
    columns = value.split(",")
    if any(column not in LABELS or column == "policy_holder_dob" for column in columns) or len(columns) != len(set(columns)):
        raise HTTPException(422, "Choose distinct policy columns from the Due List")
    columns = [field for field in columns if field != "status"]
    return columns if "policy_number" in columns else ["policy_number", *columns]


def column_groups(columns: list[str], maximum: int = 8, *, repeat=("policy_number",)) -> list[list[str]]:
    if len(columns) <= maximum:
        return [columns]
    references = [column for column in repeat if column in columns]
    remaining = [column for column in columns if column not in references]
    step = maximum - len(references)
    return [[*references, *remaining[start:start + step]]
            for start in range(0, len(remaining), step)]


def minimum_column_widths(columns):
    return [max(MIN_WIDTHS.get(field, 58),
                pdfmetrics.stringWidth(LABELS[field], "NotoSans-Bold", HEADER_SIZE) + 2 * CELL_PADDING + 2)
            for field in columns]


def family_page_size(columns):
    required = sum(minimum_column_widths(columns)) + 2 * MARGIN
    for size in (A4, landscape(A4), A3, landscape(A3), landscape(A2)):
        if required <= size[0]:
            return size
    return (required, landscape(A2)[1])


def column_widths(columns, available):
    widths = minimum_column_widths(columns)
    total = sum(widths)
    flexible = [index for index, field in enumerate(columns)
                if field in {"policy_holder", "policy_holder_dob", "address", "nominee", "email"}]
    if total > available:
        # Wrap descriptive text first; keep policy IDs, dates and phone numbers
        # wide enough to stay on one line even in a section with address/email.
        shrinking = ([index for index in flexible if columns[index] != "email"] or flexible
                     or [index for index, field in enumerate(columns) if field != "policy_number"])
        capacity = sum(widths[index] for index in shrinking)
        if capacity > total - available:
            factor = (capacity - total + available) / capacity
            return [width * factor if index in shrinking else width for index, width in enumerate(widths)]
        return [available * width / total for width in widths]
    if not flexible:
        flexible = list(range(len(columns)))
    weight = sum(WEIGHTS.get(columns[index], 1.5) for index in flexible)
    for index in flexible:
        widths[index] += (available - total) * WEIGHTS.get(columns[index], 1.5) / weight
    return widths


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
        fontSize=size, leading=size * 1.2, alignment=align, textColor=color,
        shaping=1, splitLongWords=1, spaceBefore=0, spaceAfter=0,
    ))


class PageCountCanvas(Canvas):
    def __init__(self, *args, summary="", **kwargs):
        super().__init__(*args, **kwargs)
        self._pages = []
        self._summary = summary

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        count = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setFont("NotoSans-Bold", 8.5)
            self.drawString(MARGIN, 14, self._summary)
            self.drawRightString(self._pagesize[0] - MARGIN, 14, f"Page {self._pageNumber} of {count}")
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
    parts.append(f"{'Families A-Z by family head; policies sorted by ' if view == 'family' else 'Sorted by '}{LABELS[options.get('sort_by', 'fup_date')]}, {'descending' if options.get('descending') else 'ascending'}")
    if result.get("unavailable_fup_count"):
        parts.append(f"{result['unavailable_fup_count']} policies with unavailable FUP dates excluded")
    return " | ".join(parts)


def header_cells(columns, widths):
    cells = [paragraph(LABELS[field], bold=True, size=HEADER_SIZE,
                       align=TA_LEFT if field in {"policy_holder", "policy_holder_dob", "address"} else TA_CENTER)
             for field in columns]
    heights = [cell.wrap(width - 2 * CELL_PADDING, 100)[1]
               for cell, width in zip(cells, widths, strict=True)]
    return cells, heights


def header_margin(columns, widths, scope_height, *, first):
    return (83 + scope_height if first else 39) + max(header_cells(columns, widths)[1]) + 10


def draw_header(canvas, doc, *, result, columns, widths, scope, generated, section, summary):
    width, height = doc.pagesize
    first = doc.page == 1
    canvas.saveState()
    start = date.fromisoformat(result["date_from"]).strftime("%d/%m/%Y")
    end = date.fromisoformat(result["date_to"]).strftime("%d/%m/%Y")
    canvas.setFillColor(colors.black)
    if first:
        canvas.setFillColor(NAVY)
        canvas.setFont("Times-Roman", 24)
        canvas.drawCentredString(width / 2, height - 34, "Premium Due Statement")
        canvas.setFillColor(colors.black)
        canvas.setFont("NotoSans-Bold", 10.5)
        canvas.drawCentredString(width / 2, height - 53, f"From {start} To {end}")
        canvas.setFont("NotoSans-Regular", 8.6)
        canvas.drawString(MARGIN, height - 70, "Dated: " + generated)
        _, scope_height = scope.wrap(doc.width, height)
        scope.drawOn(canvas, MARGIN, height - 76 - scope_height)
        top = height - 83 - scope_height
    else:
        canvas.setFont("NotoSans-Bold", 9)
        canvas.drawString(MARGIN, height - 27, f"From {start} To {end}")
        top = height - 39
    if section:
        canvas.setFont("NotoSans-Regular", 8.6)
        canvas.drawRightString(width - MARGIN, height - (70 if first else 27), section)
    canvas.setStrokeColor(NAVY)
    canvas.setLineWidth(.45)
    canvas.line(MARGIN, top, width - MARGIN, top)
    x = MARGIN
    cells, heights = header_cells(columns, widths)
    for cell, cell_width, cell_height in zip(cells, widths, heights, strict=True):
        cell.drawOn(canvas, x + CELL_PADDING, top - 3 - cell_height)
        x += cell_width
    bottom = top - max(heights) - 8
    canvas.line(MARGIN, bottom, width - MARGIN, bottom)
    canvas.restoreState()


def policy_cells(policy, columns, size):
    return [paragraph(
        (policy["values"]["policy_holder"] + (f" ({policy['values']['date_of_birth']})" if policy["values"]["date_of_birth"] else "")) if field == "policy_holder_dob" else
        policy["fc_code"] if field == "fc_code" else policy["values"][field],
        align=TA_RIGHT if "premium" in field or field == "sum_assured" else
              TA_LEFT if field in {"policy_holder", "policy_holder_dob", "address", "nominee", "email"} else TA_CENTER,
        size=size, color=colors.blue if field == "policy_number" else colors.black,
    ) for field in columns]


def due_document(result: dict, columns: list[str], options: dict, *, view="policy") -> bytes:
    fonts()
    family_view = view == "family"
    columns = [field for field in columns if field != "status"]
    if family_view:
        columns = [field for field in columns if field != "mobile"]
        if "policy_holder" in columns and "date_of_birth" in columns:
            columns = ["policy_holder_dob" if field == "policy_holder" else field
                       for field in columns if field != "date_of_birth"]
    contact_fields = [field for field in ("address", "mobile") if field in columns] if not family_view else []
    columns = [field for field in columns if field not in contact_fields]
    pagesize = family_page_size(columns)
    widths = column_widths(columns, pagesize[0] - 2 * MARGIN)
    # Even unusually long imported cells must stay with their policy. Grow the
    # sheet height for those exceptions rather than splitting a record.
    for policy in result["items"]:
        row_height = max(cell.wrap(width - 2 * CELL_PADDING, 100000)[1]
                         for cell, width in zip(policy_cells(policy, columns, BODY_SIZE), widths, strict=True))
        if contact_fields:
            offset = 1 if columns[0] == "fc_code" and len(columns) > 1 else 0
            split = len(columns) - 1
            if len(contact_fields) == 2 and len(columns) - offset >= 2:
                while split > offset + 1 and sum(widths[split:]) < 76:
                    split -= 1
                contact_height = max(
                    paragraph(policy["values"]["address"], size=BODY_SIZE).wrap(sum(widths[offset:split]) - 2 * CELL_PADDING, 100000)[1],
                    paragraph(policy["values"]["mobile"], size=BODY_SIZE).wrap(sum(widths[split:]) - 2 * CELL_PADDING, 100000)[1],
                )
            else:
                contact = "   ".join(policy["values"][field] for field in contact_fields)
                contact_height = paragraph(contact, size=BODY_SIZE).wrap(sum(widths[offset:]) - 2 * CELL_PADDING, 100000)[1]
            row_height += contact_height
        pagesize = (pagesize[0], max(pagesize[1], row_height + 240))
    output = io.BytesIO()
    doc = BaseDocTemplate(output, pagesize=pagesize, leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=150, bottomMargin=30, title="Premium Due Statement",
                          author="PolicyAtlas")
    # Family records occur once, with every selected field in the same table.
    # Expand the sheet instead of repeating those policies in column sections.
    groups = [columns]
    scope = paragraph(scope_text(result, options, view), size=7.6)
    _, scope_height = scope.wrap(doc.width, pagesize[1])
    story = []
    generated = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %B %Y")
    families = due_families(result["items"]) if family_view else []
    summary = f"Total policies: {len(result['items']):,}"
    if family_view:
        summary += f" | Total families: {len(families):,}"
    for index, fields in enumerate(groups):
        widths = column_widths(fields, doc.width)
        template_id = f"columns-{index}"
        draw = partial(draw_header, result=result, columns=fields, widths=widths, scope=scope,
                       generated=generated, summary=summary,
                       section=f"Details {index + 1} of {len(groups)}" if len(groups) > 1 else "")
        continuation_margin = header_margin(fields, widths, scope_height, first=False)
        frame_height = pagesize[1] - continuation_margin - doc.bottomMargin

        def frame(top_margin):
            return Frame(MARGIN, doc.bottomMargin, doc.width, pagesize[1] - top_margin - doc.bottomMargin,
                         leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)

        if index == 0:
            doc.topMargin = header_margin(fields, widths, scope_height, first=True)
            doc.addPageTemplates(PageTemplate(id="first", frames=frame(doc.topMargin), onPage=draw,
                                              autoNextPageTemplate=template_id))
        doc.addPageTemplates(PageTemplate(id=template_id, frames=frame(continuation_margin), onPage=draw))
        if index:
            story.extend([NextPageTemplate(template_id), PageBreak()])
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), CELL_PADDING), ("RIGHTPADDING", (0, 0), (-1, -1), CELL_PADDING),
                 ("TOPPADDING", (0, 0), (-1, -1), .5), ("BOTTOMPADDING", (0, 0), (-1, -1), .5)]
        if not family_view:
            rows, contact_style = [], []
            for policy in result["items"]:
                start = len(rows)
                rows.append(policy_cells(policy, fields, BODY_SIZE))
                if contact_fields:
                    footer = [""] * len(fields)
                    offset = 1 if fields[0] == "fc_code" and len(fields) > 1 else 0
                    if "address" in contact_fields and "mobile" in contact_fields and len(fields) - offset >= 2:
                        split = len(fields) - 1
                        while split > offset + 1 and sum(widths[split:]) < 76:
                            split -= 1
                        footer[offset] = paragraph(policy["values"]["address"], size=BODY_SIZE)
                        footer[split] = paragraph(policy["values"]["mobile"], size=BODY_SIZE, align=TA_RIGHT)
                        contact_style.extend([("SPAN", (offset, start + 1), (split - 1, start + 1)),
                                              ("SPAN", (split, start + 1), (-1, start + 1))])
                    else:
                        footer[offset] = paragraph("   ".join(policy["values"][field] for field in contact_fields), size=BODY_SIZE)
                        contact_style.append(("SPAN", (offset, start + 1), (-1, start + 1)))
                    rows.append(footer)
                    contact_style.append(("NOSPLIT", (0, start), (-1, start + 1)))
            table = LongTable(rows, colWidths=widths, splitByRow=1, splitInRow=0, hAlign="LEFT",
                              style=TableStyle(style + contact_style))
            story.append(table)
            continue
        for family in families:
            code = family["fc_code"] or "No FC Code"
            heading = (code[:120] + ("..." if len(code) > 120 else "")) + "  |  " + family["name"][:120]
            rows = [[paragraph(heading, bold=True, size=9)] + [""] * (len(fields) - 1)]
            rows.extend(policy_cells(policy, fields, BODY_SIZE) for policy in family["policies"])
            phone = "Ph. No.- " + ("; ".join(family["phones"]) or "-")
            head = family["family_head"]
            # Head details also cover heads outside the selected due period.
            family_address = head["address"] if head else family["policies"][0]["values"]["address"]
            address = "Add.- " + (family_address.strip() or "-")
            missing = family["premium_unavailable_count"]
            amount = family["total_premium"] if missing < family["policy_count"] else "Unavailable"
            if missing:
                address += f"\nSubtotal excludes {missing} blank or invalid premium(s)."
            total = amount
            footer = [""] * len(fields)
            spans = [("SPAN", (0, 0), (-1, 0))]
            if len(fields) >= 3:
                # One compact line: phone below the name, address across the
                # middle, subtotal directly below the Premium column.
                footer[0] = paragraph(phone, bold=True, size=BODY_SIZE)
                footer[1] = paragraph(address, size=BODY_SIZE)
                footer[-1] = paragraph(total, bold=True, size=BODY_SIZE, align=TA_RIGHT, color=NAVY)
                spans.append(("SPAN", (1, -1), (-2, -1)))
            elif len(fields) == 2:
                footer[0] = paragraph(phone + "   " + address, size=BODY_SIZE)
                footer[1] = paragraph(total, bold=True, size=BODY_SIZE, align=TA_RIGHT, color=NAVY)
            else:
                footer[0] = paragraph(phone + "\n" + address + "\n" + total, size=BODY_SIZE)
            rows.append(footer)
            table = LongTable(rows, colWidths=widths, repeatRows=1, splitByRow=1, splitInRow=0, hAlign="LEFT",
                              style=TableStyle(style + spans + [("LINEBELOW", (0, -1), (-1, -1), .45, NAVY)]))
            _, table_height = table.wrap(doc.width, frame_height)
            keep_height = min(frame_height, pagesize[1] - doc.topMargin - doc.bottomMargin) if index == 0 else frame_height
            story.append(KeepTogether([table]) if table_height <= keep_height else table)
            story.append(Spacer(1, 3))
    doc.build(story, canvasmaker=partial(PageCountCanvas, summary=summary))
    return output.getvalue()
