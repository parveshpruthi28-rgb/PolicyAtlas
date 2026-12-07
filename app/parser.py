"""Layout-specific extractor for the N. B. Statement, without value coercion."""

from app.payment_modes import canonical_mode

import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

import pdfplumber

PARSER_VERSION = "nb-statement-v3"
TABLE_FIELDS = (
    "f_code",
    "policy_holder",
    "date_of_birth",
    "policy_number",
    "commencement_date",
    "fup_date",
    "plan",
    "term",
    "ppt",
    "sum_assured",
    "base_premium",
    "total_premium",
    "mode",
    "nominee",
    "neft",
    "maturity_date",
    "agent_code",
)
BOUNDS = (0, 49, 164, 215, 265, 317, 369, 396, 422, 445, 500, 544, 585, 602, 662.8, 688, 738, 790)


class ExtractionError(ValueError):
    pass


@dataclass
class Extraction:
    rows: list[dict[str, str]]
    warnings: list[list[str]]
    controls: dict
    details: list[dict] | None = None


def line_text(words: list[dict]) -> str:
    lines: list[tuple[float, list[dict]]] = []
    for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if not lines or abs(word["top"] - lines[-1][0]) > 2:
            lines.append((word["top"], [word]))
        else:
            lines[-1][1].append(word)
    return " ".join(
        " ".join(w["text"] for w in sorted(ws, key=lambda w: w["x0"])) for _, ws in lines
    )


def contact_words(words: list[dict]) -> list[dict]:
    """Exclude NEFT issue annotations without truncating long contact lines."""
    excluded = set()
    for index, word in enumerate(words):
        if word["text"] != "ISSUED" or abs(word["x0"] - 627) > 4:
            continue
        on = next((i for i, candidate in enumerate(words)
                   if candidate["text"] == "ON" and abs(candidate["x0"] - 661.6) < 4
                   and abs(candidate["top"] - word["top"]) < 2), None)
        date = next((i for i, candidate in enumerate(words)
                     if re.fullmatch(r"-|\d{2}/\d{2}/\d{4}", candidate["text"])
                     and abs(candidate["x0"] - 676.8) < 4
                     and abs(candidate["top"] - word["top"]) < 2), None)
        if on is not None and date is not None:
            excluded.update((index, on, date))
    return [word for index, word in enumerate(words) if index not in excluded]


def value_warnings(row: dict[str, str]) -> list[str]:
    warnings = []
    for field in ("policy_holder", "date_of_birth"):
        if not row[field]:
            warnings.append(f"Missing in source: {field}")
    for field in ("date_of_birth", "commencement_date", "fup_date", "maturity_date"):
        if row[field]:
            try:
                datetime.strptime(row[field], "%d/%m/%Y")
            except ValueError:
                warnings.append(f"Unrecognized date in {field}; original text retained")
    return warnings


def extract_nb(data: bytes, *, max_pages: int = 100, max_rows: int = 5000) -> Extraction:
    try:
        return _extract(data, max_pages=max_pages, max_rows=max_rows)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(
            "PDF cannot be read; it may be corrupted or password-protected"
        ) from exc


def _extract(data: bytes, *, max_pages: int, max_rows: int) -> Extraction:
    rows = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if not pdf.pages or len(pdf.pages) > max_pages:
            raise ExtractionError(f"PDF must contain between 1 and {max_pages} pages")
        try:
            control_match = re.search(
                r"Total no\. of Policies\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)",
                pdf.pages[-1].extract_text() or "",
            )
        finally:
            pdf.pages[-1].close()
        if not control_match:
            raise ExtractionError(
                "Unsupported report: N. B. Statement totals not found; scanned PDFs require OCR"
            )
        controls = dict(
            zip(
                ("policies", "sum_assured", "base_premium", "total_premium"),
                map(int, control_match.groups()),
                strict=True,
            )
        )
        for page in pdf.pages:
            try:
                if abs(page.width - 841.92) > 5 or abs(page.height - 595.32) > 5:
                    raise ExtractionError("Unsupported page dimensions for this report parser")
                words = page.extract_words(x_tolerance=2, y_tolerance=2)
                header = next((w for w in words if w["text"] == "F.Code"), None)
                if not header:
                    raise ExtractionError(f"Unsupported layout on page {page.page_number}")
                required = {"D.O.B.", "Nominee", "NEFT", "B.Prem", "T.Prem"}
                header_words = {w["text"] for w in words if abs(w["top"] - header["top"]) < 2}
                if not required.issubset(header_words):
                    raise ExtractionError(f"Unrecognized columns on page {page.page_number}")
                anchors = {
                    "F.Code": 15,
                    "D.O.B.": 169,
                    "B.Prem": 505,
                    "T.Prem": 554,
                    "Nominee": 604,
                    "NEFT": 663,
                }
                for label, expected_x in anchors.items():
                    if not any(
                        w["text"] == label
                        and abs(w["x0"] - expected_x) < 4
                        and abs(w["top"] - header["top"]) < 2
                        for w in words
                    ):
                        raise ExtractionError(
                            f"Unsupported column positions on page {page.page_number}"
                        )
                footer_top = min(
                    (w["top"] for w in words if w["text"] in {"When", "Total"}), default=page.height
                )
                # F Code is optional. Also recognize a policy number with numeric
                # base/total premiums on the same line; ordinary contact text
                # spanning these columns must not become a new policy row.
                candidates = [w for w in words if header["top"] + 3 < w["top"] < footer_top and (
                    (w["x0"] < 49 and re.fullmatch(r"[Ff][A-Za-z0-9]+", w["text"]))
                    or (215 <= w["x0"] < 265 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", w["text"])
                        and all(any(lo <= cell["x0"] < hi and abs(cell["top"] - w["top"]) < 2
                                    and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", cell["text"])
                                    for cell in words) for lo, hi in [(500, 544), (544, 585)]))
                )]
                starts = []
                for candidate in sorted(candidates, key=lambda w: w["top"]):
                    if not starts or abs(candidate["top"] - starts[-1]["top"]) >= 2:
                        starts.append(candidate)
                first_top = starts[0]["top"] if starts else footer_top
                contacts = contact_words(words)
                leading = line_text([w for w in contacts if header["top"] + 3 < w["top"] < first_top - 2])
                if leading:
                    if not rows:
                        raise ExtractionError("Unattached text before the first policy")
                    rows[-1]["_continuation"] = (rows[-1]["_continuation"] + " " + leading).strip()
                for i, start in enumerate(starts):
                    y = start["top"]
                    end = starts[i + 1]["top"] - 2 if i + 1 < len(starts) else footer_top - 2
                    main = sorted([w for w in words if abs(w["top"] - y) < 2], key=lambda w: w["x0"])
                    row = {
                        field: " ".join(w["text"] for w in main if lo <= w["x0"] < hi)
                        for field, lo, hi in zip(TABLE_FIELDS, BOUNDS[:-1], BOUNDS[1:], strict=True)
                    }
                    row["_continuation"] = line_text([w for w in contacts if y + 2 < w["top"] < end])
                    row["source_page"] = str(page.page_number)
                    rows.append(row)
                    if len(rows) > max_rows:
                        raise ExtractionError(f"PDF exceeds {max_rows} policy rows")
            finally:
                # Continuation text has already been copied into rows.
                page.close()

    for row in rows:
        continuation = row.pop("_continuation")
        contact = re.fullmatch(r"(.*?),\s*email-(.*?),\s*Mobile-(.*)", continuation, re.I)
        if not contact:
            raise ExtractionError(
                f"Could not associate contact details on page {row['source_page']}"
            )
        # Whitespace used for page layout is normalized, but field values are not typed/coerced.
        row["address"], row["email"], row["mobile"] = [s.strip() for s in contact.groups()]
        row["address"] = row["address"].strip(", ")

    if len(rows) != controls["policies"]:
        raise ExtractionError("Extracted policy count does not match the report total")
    totals = {}
    for field in ("sum_assured", "base_premium", "total_premium"):
        try:
            totals[field] = sum((Decimal(r[field]) for r in rows), Decimal(0))
        except InvalidOperation as exc:
            raise ExtractionError(f"Cannot reconcile source totals for {field}") from exc
        if not totals[field].is_finite() or totals[field] != controls[field]:
            raise ExtractionError(f"Extracted {field} does not match the report total")
    warnings = [value_warnings(row) for row in rows]
    for row, messages in zip(rows, warnings, strict=True):
        raw_mode = row["mode"]
        row["mode"] = canonical_mode(raw_mode)
        if raw_mode and not row["mode"]:
            messages.append(f"Unrecognized payment mode {raw_mode!r}; left blank for review.")
    counts = Counter(row["policy_number"] for row in rows)
    for row, messages in zip(rows, warnings, strict=True):
        if counts[row["policy_number"]] > 1:
            messages.append("Policy number occurs more than once in this PDF; choose one row")
    return Extraction(rows=rows, warnings=warnings, controls=controls)
