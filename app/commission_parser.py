"""Extract only the Agency Commission - Details annexure of commission bills."""

import io
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

import pdfplumber

from app.parser import Extraction, ExtractionError
from app.schemas import POLICY_FIELDS

PARSER_VERSION = "agency-commission-v6"
COMMISSION_FIELDS = frozenset({
    "policy_number", "policy_holder", "plan", "ppt", "fup_date",
    "commencement_date", "base_premium", "total_premium", "agent_code",
})
DATE = r"\d{2}/\d{2}/\d{4}"
MONEY = r"-?\d[\d,]*(?:\.\d+)?"
ROW = re.compile(
    rf"^(?P<serial>\d+)\s+(?P<name>.+?)\s+(?P<policy>\d+)\s+"
    rf"(?P<plan>\d+)-(?P<term>\d+)\s+(?P<due>{DATE})\s+(?P<risk>{DATE})\s+"
    rf"\S+\s+(?:(?P<adjustment>{DATE}|[-—])\s+)?(?P<premium>{MONEY})\s+{MONEY}\s*$"
)
TOTAL = re.compile(rf"(?P<kind>Page|Grand) Total\s+Premium\s*:\s*(?P<premium>{MONEY})\b")
GRAND_TOTAL_LINE = re.compile(
    rf"Grand Total\s+Premium\s*:\s*(?P<premium>{MONEY})\s+Commission\s*:\s*{MONEY}\s*"
)
HEADER = "S.No PH Name PolicyNo Pln/Tm DueDt Risk Date CBO Adj.Date Premium Commn."


def header_agent_codes(page) -> list[dict]:
    """Read only the labelled header field, never branch/leader codes or filenames."""
    header_page = page.crop((0, 0, page.width, min(180, page.height)))
    try:
        lines = (header_page.extract_text() or "").splitlines()
    finally:
        header_page.close()
    headers = []
    for line in lines:
        match = re.match(r"^\s*(?:Agent|Agency)\s+Code\s*:\s*(.*)$", line, re.IGNORECASE)
        if not match:
            continue
        tokens = match[1].split()
        if not tokens or tokens[0] in {"-", "—"}:
            continue
        raw = tokens[0]
        if raw.upper() == "LIC" and len(tokens) > 1:
            raw += " " + tokens[1]
        elif len(tokens) > 1 and tokens[1].upper() == "LIC":
            raw += " " + tokens[1]
        code = re.sub(r"^LIC\s*", "", raw, count=1, flags=re.IGNORECASE)
        code = re.sub(r"\s*LIC$", "", code, count=1, flags=re.IGNORECASE)
        if not re.fullmatch(r"[A-Za-z0-9]+", code) or not any(c.isdigit() for c in code):
            raise ExtractionError(f"Unrecognized agent code header on page {page.page_number}")
        headers.append({"page": page.page_number, "raw": raw, "agent_code": code})
    return headers


def parse_date(value: str) -> datetime:
    return datetime.strptime(value, "%d/%m/%Y")


def extract_commission(data: bytes, *, max_pages: int = 100, max_rows: int = 5000) -> Extraction:
    try:
        return _extract(data, max_pages=max_pages, max_rows=max_rows)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(
            "Commission bill cannot be read; it may be corrupted or password-protected"
        ) from exc


def _extract(data: bytes, *, max_pages: int, max_rows: int) -> Extraction:
    source = []
    agent_headers = []
    grand_total = None
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if not pdf.pages or len(pdf.pages) > max_pages:
            raise ExtractionError(f"PDF must contain between 1 and {max_pages} pages")
        for page in pdf.pages:
            try:
                agent_headers.extend(header_agent_codes(page))
                lines = (page.extract_text() or "").replace("(cid:10)", "").splitlines()
                title = next((i for i, line in enumerate(lines) if line.strip().startswith(
                    "Agency Commission - Details"
                )), None)
                if title is None:
                    # Summary-only pages are not policy data. Never skip an annexure continuation.
                    if any(ROW.fullmatch(line.strip()) for line in lines):
                        raise ExtractionError(f"Missing commission detail heading on page {page.page_number}")
                    # Some bills overflow just the grand total and footer onto a final page.
                    # Accept that narrow layout only after validated detail pages, so a
                    # summary's similarly named total cannot stand in for annexure totals.
                    content = [line.strip() for line in lines if line.strip()]
                    grand_totals = [match for line in content if (match := GRAND_TOTAL_LINE.fullmatch(line))]
                    if source and grand_totals:
                        if grand_total is not None or len(grand_totals) != 1:
                            raise ExtractionError("Repeated commission grand total")
                        if page.page_number != len(pdf.pages) or any(
                            not GRAND_TOTAL_LINE.fullmatch(line) and not line.startswith("( Page No")
                            for line in content
                        ):
                            raise ExtractionError(f"Unrecognized commission total page {page.page_number}")
                        if abs(page.width - 595.28) > 5 or abs(page.height - 841.89) > 5:
                            raise ExtractionError("Unsupported page dimensions for the commission bill")
                        grand_total = Decimal(grand_totals[0]["premium"].replace(",", ""))
                    continue
                if abs(page.width - 595.28) > 5 or abs(page.height - 841.89) > 5:
                    raise ExtractionError("Unsupported page dimensions for the commission bill")
                if title + 1 >= len(lines) or " ".join(lines[title + 1].split()) != HEADER:
                    raise ExtractionError(f"Unrecognized commission columns on page {page.page_number}")
                page_premium = Decimal(0)
                page_total = None
                for raw in lines[title + 2:]:
                    line = raw.strip()
                    total = TOTAL.match(line)
                    if total:
                        premium = Decimal(total["premium"].replace(",", ""))
                        if total["kind"] == "Page":
                            if page_total is not None:
                                raise ExtractionError("Repeated commission page total")
                            page_total = premium
                        else:
                            if grand_total is not None:
                                raise ExtractionError("Repeated commission grand total")
                            grand_total = premium
                        continue
                    if line.startswith("( Page No") or not line:
                        continue
                    match = ROW.fullmatch(line)
                    if not match or page_total is not None or grand_total is not None:
                        raise ExtractionError(f"Unrecognized commission detail row on page {page.page_number}")
                    adjustment = match["adjustment"] or ""
                    if adjustment in {"-", "—"}:
                        adjustment = ""
                    date_warnings = []
                    for label, value in (("DueDt", match["due"]), ("Risk Date", match["risk"]), ("Adj.Date", adjustment)):
                        if not value:
                            continue
                        try:
                            parse_date(value)
                        except ValueError:
                            date_warnings.append(
                                f"Invalid commission {label} {value!r} on page {page.page_number}, "
                                f"source row {match['serial']}; original text retained for review."
                            )
                    values = dict.fromkeys(POLICY_FIELDS, "")
                    values.update({
                        "policy_number": match["policy"], "policy_holder": match["name"],
                        "plan": match["plan"], "ppt": match["term"], "fup_date": match["due"],
                        "commencement_date": match["risk"], "base_premium": match["premium"],
                        "total_premium": match["premium"],
                    })
                    source.append({
                        "serial": int(match["serial"]), "page": page.page_number,
                        "adjustment_date": adjustment,
                        "warnings": date_warnings,
                        "values": values,
                    })
                    page_premium += Decimal(match["premium"].replace(",", ""))
                    if len(source) > max_rows:
                        raise ExtractionError(f"PDF exceeds {max_rows} commission detail rows")
                if page_total is None or page_premium != page_total:
                    raise ExtractionError(f"Commission premium page total mismatch on page {page.page_number}")
            finally:
                # Also release summary-only pages and pages that fail validation.
                page.close()
    if not source or grand_total is None:
        raise ExtractionError(
            "Unsupported report: Agency Commission - Details and totals are required; scanned PDFs require OCR"
        )
    if [row["serial"] for row in source] != list(range(1, len(source) + 1)):
        raise ExtractionError("Commission detail row sequence is incomplete or duplicated")
    if sum((Decimal(r["values"]["base_premium"].replace(",", "")) for r in source), Decimal(0)) != grand_total:
        raise ExtractionError("Commission premium grand total mismatch")
    codes = {header["agent_code"] for header in agent_headers}
    if len(codes) > 1:
        raise ExtractionError("Commission bill contains conflicting agent codes; upload one agency's bill per PDF")
    agent_code = next(iter(codes), "")
    for row in source:
        row["values"]["agent_code"] = agent_code
    grouped = defaultdict(list)
    for row in source:
        grouped[row["values"]["policy_number"]].append(row)
    rows, warnings, details = [], [], []
    compare = COMMISSION_FIELDS - {"policy_number", "fup_date"}
    for group in grouped.values():
        # Order the printed year/month/day even for impossible calendar dates.
        # Never normalize source dates; FUP calculation still requires valid dates.
        # Tie breaks by source serial, but conflicting ties still require review.
        selected = max(group, key=lambda row: (
            tuple(int(part) for part in reversed(row["values"]["fup_date"].split("/"))),
            row["serial"],
        ))
        conflicting_fields = sorted(key for key in compare if len({r["values"][key] for r in group}) > 1)
        messages = [] if agent_code else [
            "Agent code is missing from the bill header. Existing agent codes will be kept; new policies have no agent code."
        ]
        messages.extend(message for row in group for message in row["warnings"])
        if len(group) > 1:
            messages.append(
                f"Grouped {len(group)} installments; selected DueDt {selected['values']['fup_date']} "
                f"from source row {selected['serial']}. Premium is from that row, not summed."
            )
        if conflicting_fields:
            messages.append("Repeated commission rows disagree on: " + ", ".join(conflicting_fields))
        rows.append(selected["values"])
        warnings.append(messages)
        details.append({
            "selected_serial": selected["serial"], "selected_page": selected["page"],
            "selected_adjustment_date": selected["adjustment_date"],
            "agent_code_headers": agent_headers,
            "conflicting_fields": conflicting_fields,
            "source_rows": [
                {"serial": r["serial"], "page": r["page"], "adjustment_date": r["adjustment_date"],
                 "values": {key: value for key, value in r["values"].items() if key in COMMISSION_FIELDS}}
                for r in group
            ],
        })
    return Extraction(rows, warnings, {
        "source_rows": len(source), "policies": len(rows),
        "premium": str(grand_total), "repeated_policies": sum(len(g) > 1 for g in grouped.values()),
    }, details)
