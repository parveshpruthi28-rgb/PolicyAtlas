"""Read the single-page LIC First Premium Receipt table layout."""

import io
import re
from datetime import date

import pdfplumber

from app.parser import Extraction, ExtractionError
from app.policy_dates import parse_policy_date
from app.schemas import PolicyValues

PARSER_VERSION = "lic-fpr-v4"
FPR_FIELDS = frozenset({"date_of_birth", "term", "sum_assured", "mode", "fup_date",
                        "nominee", "maturity_date", "address", "mobile", "commencement_date", "ppt",
                        "agent_code", "base_premium", "total_premium"})
LABELS = {
    "policy number": "policy_number", "name": "policy_holder", "sum assured": "sum_assured",
    "date of commencement": "commencement_date", "date of risk": "commencement_date", "next premium due": "fup_date",
    "mode of prem": "mode", "mode of premium": "mode", "policy term": "term", "prem paying term": "ppt",
    "date of maturity": "maturity_date", "proposer address": "address",
    "mobile": "mobile", "mobile no": "mobile", "mobile number": "mobile",
    "agency code": "agent_code", "installment prem": "base_premium",
    "instalment prem": "base_premium", "instalment premium": "base_premium", "installment premium": "base_premium",
}


def label(value):
    return " ".join(re.sub(r"[.:]", "", value or "").split()).casefold()


def labelled_lines(page):
    """Find text labels independently of borders, blank cells and rounded cards."""
    lines = []
    for word in sorted(page.extract_words(), key=lambda item: (item["top"], item["x0"])):
        matching = next((line for line in reversed(lines) if abs(line[0]["top"] - word["top"]) <= 3), None)
        if matching is None:
            lines.append([word])
        else:
            matching.append(word)
    return [sorted(line, key=lambda word: word["x0"]) for line in lines]


def spatial_fields(page, raw):
    lines = labelled_lines(page)
    sections = []
    for line in lines:
        text = label(" ".join(word["text"] for word in line))
        if text == "proposer life assured" or text == "life assured":
            sections.append(line[0]["top"])
    personal_top = min(sections, default=page.height)
    policy_top = next((line[0]["top"] for line in lines
                       if "policy number" in label(" ".join(word["text"] for word in line))), 0)
    found = {}
    for line in lines:
        anchors = []
        index = 0
        while index < len(line):
            for end in range(min(len(line), index + 5), index, -1):
                key = label(" ".join(word["text"] for word in line[index:end]))
                field = LABELS.get(key)
                # Never mistake supplementary benefits for the main sum assured,
                # or a proposer/nominee Name for the policyholder's name.
                if field == "sum_assured" and index and line[index - 1]["text"].upper() in {"AB", "TIR", "ADDB", "DB"}:
                    field = None
                if field == "policy_holder" and not policy_top <= line[index]["top"] < personal_top:
                    field = None
                if field:
                    anchors.append((index, end, field))
                    index = end
                    break
            else:
                index += 1
                continue
            continue
        for position, (_start, end, field) in enumerate(anchors):
            if field == "address":
                continue  # Address is a multiline, explicitly bounded block.
            stop = anchors[position + 1][0] if position + 1 < len(anchors) else len(line)
            # Separate columns can include non-policy fields (AB sum assured,
            # clause number, supervisor code). A large gap starts another cell.
            value_words = []
            for word in line[end:stop]:
                if value_words and word["x0"] - value_words[-1]["x1"] > 35:
                    break
                value_words.append(word)
            value = " ".join(word["text"] for word in value_words).strip()
            if not value:
                continue
            if field in found and found[field] != value:
                raise ExtractionError(f"Conflicting FPR values for {field}; review the receipt manually")
            found[field] = value
    for field, value in found.items():
        if not raw.get(field):
            raw[field] = value

    # Life Assured DOB is authoritative, even when the proposer has another DOB.
    if not raw.get("date_of_birth") and sections:
        bottom = next((line[0]["top"] for line in lines if line[0]["top"] > personal_top + 10
                       and any(label(word["text"]) == "proposal" for word in line)), personal_top + 65)
        block = page.crop((page.width / 2, personal_top + 5, page.width, min(bottom, page.height)))
        match = re.search(r"(?im)\bDOB\s*:\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})", block.extract_text() or "")
        if match:
            raw["date_of_birth"] = match[1]

    if not raw.get("address"):
        for line in lines:
            if label(" ".join(word["text"] for word in line)).startswith("proposer address"):
                top = max(word["bottom"] for word in line) + 1
                left = line[0]["x0"]
                block = page.crop((left, top, page.width / 2, min(top + 120, page.height)))
                address = []
                for text in (block.extract_text() or "").splitlines():
                    if re.match(r"(?i)^pin\s*code\s*:", text):
                        address.append(re.sub(r"(?i)^pin\s*code\s*:\s*", "", text))
                        break
                    if re.match(r"(?i)^(dear\b|mobile\b|your proposal\b)", text):
                        break
                    address.append(text)
                if address:
                    raw["address"] = " ".join(address)
                break

    nominees = []
    for line in lines:
        for index, word in enumerate(line[:-1]):
            if label(word["text"]) == "nominee" and line[index + 1]["text"] in {"1", "2", "3", "4"}:
                right = next((item["x0"] - 4 for item in line[index + 2:] if label(item["text"]) == "nominee"), page.width)
                top = max(word["bottom"], line[index + 1]["bottom"]) + 1
                block = page.crop((max(0, word["x0"] - 4), top, right, min(top + 60, page.height)))
                match = re.search(r"(?im)^Name[ \t]*:[ \t]*([^\n]+)", block.extract_text() or "")
                if match and match[1].strip():
                    nominees.append(match[1].strip())
    return nominees


def extract_fpr(data: bytes, *, max_pages=100, max_rows=5000) -> Extraction:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) != 1 or max_pages < 1 or max_rows < 1:
                raise ExtractionError("Choose an FPR PDF containing one receipt on one page")
            # Ignore large rotated watermarks, while keeping normal headings
            # even when a different receipt template uses a larger font.
            def receipt_text(obj):
                matrix = obj.get("matrix", (1, 0, 0, 1, 0, 0))
                return (obj.get("object_type") != "char" or obj.get("size", 0) <= 14
                        or abs(matrix[1]) < .01 and abs(matrix[2]) < .01)

            page = pdf.pages[0].filter(receipt_text)
            if "first premium receipt" not in " ".join((page.extract_text() or "").split()).casefold():
                raise ExtractionError("First Premium Receipt heading not found; scanned PDFs require OCR")
            tables = page.extract_tables()
            values = PolicyValues(policy_number="PENDING").model_dump()
            values["policy_number"] = ""
            warnings = []
            raw = {}
            nominees = []
            for table in tables:
                for row in table:
                    for index in range(0, len(row) - 1, 2):
                        field = LABELS.get(label(row[index]))
                        if field:
                            value = " ".join((row[index + 1] or "").split())
                            if field in raw and raw[field] and value and raw[field] != value:
                                raise ExtractionError(f"Conflicting FPR values for {field}; review the receipt manually")
                            raw[field] = value
                if table and len(table) > 1:
                    for index, heading in enumerate(table[0]):
                        if label(heading) == "life assured" and index < len(table[1]):
                            dob = re.search(r"(?im)^DOB[ \t]*:[ \t]*([^\n]*)", table[1][index] or "")
                            if dob:
                                raw["date_of_birth"] = dob.group(1).strip()
                        if re.fullmatch(r"nominee\s*[1-4]", label(heading)) and index < len(table[1]):
                            name = re.search(r"(?im)^Name[ \t]*:[ \t]*([^\n]*)", table[1][index] or "")
                            if name and name.group(1).strip():
                                nominees.append(name.group(1).strip())
                for index, row in enumerate(table):
                    if row and label(row[0]) == "proposer address" and index + 1 < len(table):
                        following = table[index + 1]
                        if len(following) > 1 and label(following[0]) == "pin code" and following[1]:
                            address = raw.get("address", "")
                            pin = following[1].strip()
                            if address and pin not in address:
                                raw["address"] = address + ", " + pin
            positioned_nominees = spatial_fields(page, raw)
            if not nominees:
                nominees = positioned_nominees
            if not raw.get("policy_number") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", raw["policy_number"]):
                raise ExtractionError("A valid policy number was not found in the FPR table")
            for field in {"policy_number", "policy_holder"} | FPR_FIELDS:
                values[field] = raw.get(field, "")
            values["nominee"] = "; ".join(dict.fromkeys(nominees))
            # Receipt totals may contain taxes/other amounts. Use the explicitly
            # labelled installment premium for both app premium fields.
            values["total_premium"] = values["base_premium"]
            for field in ["date_of_birth", "commencement_date", "maturity_date", "fup_date"]:
                source = raw.get(field, "")
                parsed = parse_policy_date(source)
                if parsed is None and re.fullmatch(r"\d{1,2}-\d{1,2}-\d{4}", source):
                    parsed = parse_policy_date(source.replace("-", "/"))
                if field == "fup_date" and parsed is None:
                    partial = re.fullmatch(r"(\d{1,2})/(\d{4})", source)
                    commencement = parse_policy_date(values["commencement_date"])
                    if partial and commencement:
                        try:
                            parsed = date(int(partial[2]), int(partial[1]), commencement.day)
                            warnings.append("FUP day taken from the receipt's commencement date; month/year taken from Next Premium Due. Verify before saving.")
                        except ValueError:
                            warnings.append("The commencement day does not exist in the next-due month; FUP was left blank for manual review.")
                values[field] = f"{parsed.day:02d}/{parsed.month:02d}/{parsed.year:04d}" if parsed else ""
                if source and not parsed:
                    warnings.append(f"{field}: source {source!r} is incomplete or invalid; enter a full date manually.")
            mode = raw.get("mode", "")
            known = {"M", "MLY", "Q", "QLY", "H", "HLY", "Y", "YLY", "SINGLE"}
            # Receipts can print full names instead of register abbreviations.
            # Match complete labels only: e.g. "Bi Monthly" stays ambiguous.
            mode_name = re.sub(r"[\s.-]+", "", mode).casefold()
            names = {"monthly": "M", "quarterly": "Q", "halfyearly": "H",
                     "semiannual": "H", "semiannually": "H", "semiyearly": "H",
                     "yearly": "Y", "annual": "Y", "annually": "Y",
                     "singlepremium": "SINGLE"}
            values["mode"] = mode.upper() if mode.upper() in known else names.get(mode_name, "")
            if mode in {"1", "3", "6", "12"}:
                start = parse_policy_date(values["commencement_date"])
                due = parse_policy_date(values["fup_date"])
                partial = re.fullmatch(r"(\d{1,2})/(\d{4})", raw.get("fup_date", ""))
                year, month = (due.year, due.month) if due else (int(partial[2]), int(partial[1])) if partial and 1 <= int(partial[1]) <= 12 else (None, None)
                if start and year and (year - start.year) * 12 + month - start.month == int(mode):
                    values["mode"] = {"1": "M", "3": "Q", "6": "H", "12": "Y"}[mode]
                    warnings.append(f"Mode of Prem. {mode} mapped to {values['mode']} using the commencement/next-due month interval; verify before saving.")
            if mode and not values["mode"]:
                warnings.append(f"Payment mode {mode!r} is ambiguous; select the payment mode manually.")
            if not values["mobile"]:
                warnings.append("No mobile number found in the FPR; saved mobile numbers will be kept.")
            PolicyValues.model_validate(values)
            return Extraction(rows=[values], warnings=[warnings], controls={"policies": 1},
                              details=[{"fpr": {"next_premium_due": raw.get("fup_date", ""), "mode_of_premium": mode}}])
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("FPR PDF cannot be read in the supported receipt layout") from exc


def fpr_values(values: dict, policy) -> dict:
    """Fill missing details and advance FUP only to a valid later date."""
    if policy is None:
        return dict(values)
    result = {}
    for field, incoming in values.items():
        current = getattr(policy, field)
        if field == "fup_date":
            incoming_date = parse_policy_date(incoming or "")
            current_date = parse_policy_date(current or "")
            replace = incoming_date is not None and (
                not (current or "").strip()
                or (current_date is not None and incoming_date > current_date)
            )
        else:
            replace = field in FPR_FIELDS and not (current or "").strip()
        result[field] = incoming if replace else current
    return result
