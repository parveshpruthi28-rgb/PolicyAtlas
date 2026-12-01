"""Read a bounded XLSX Policy List export without executing spreadsheet content."""
import io
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from posixpath import normpath
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from app.parser import Extraction, ExtractionError
from app.policy_dates import parse_policy_date
from app.schemas import PolicyValues

PARSER_VERSION = "policy-xlsx-v2"
MAX_POLICY_ROWS = 2500
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_EXPANDED_BYTES = 16 * 1024 * 1024
MIME_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
HEADERS = {
    "policyholder": "policy_holder", "dob": "date_of_birth", "dateofbirth": "date_of_birth",
    "mobile": "mobile", "email": "email", "address": "address",
    "policynumber": "policy_number", "policyno": "policy_number", "agencycode": "agent_code",
    "commecementdate": "commencement_date", "commencementdate": "commencement_date",
    "plan": "plan", "term": "term", "ppt": "ppt", "sumassured": "sum_assured",
    "mode": "mode", "paymentmode": "mode", "fupdate": "fup_date",
    "premium": "total_premium", "nominee": "nominee", "maturitydate": "maturity_date",
    # Abbreviated policy exports use these exact labels. Do not fuzzy-match
    # similar internal columns such as PolCode, PolDOB, or FupNew.
    "polnum": "policy_number", "cname": "policy_holder", "doc": "commencement_date",
    "dom": "maturity_date", "fup": "fup_date", "sa": "sum_assured",
    "prem": "total_premium", "nom": "nominee", "agent": "agent_code",
    "mob": "mobile", "mail": "email", "neft": "neft",
    "add1": "address_line1", "add2": "address_line2", "add3": "address_line3",
    "pin": "address_pin",
}
ADDRESS_PARTS = ("address_line1", "address_line2", "address_line3", "address_pin")
DATES = {"date_of_birth", "commencement_date", "fup_date", "maturity_date"}
MODES = {"M": "M", "MLY": "MLY", "MONTHLY": "M", "Q": "Q", "QLY": "QLY", "QUARTERLY": "Q",
         "H": "H", "HLY": "HLY", "HALFYEARLY": "H", "Y": "Y", "YLY": "YLY", "YEARLY": "Y",
         "ANNUAL": "Y", "S": "SINGLE", "SINGLE": "SINGLE", "SINGLEPREMIUM": "SINGLE"}


def normalized(value):
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def row_limit_message(max_rows: int) -> str:
    return f"Excel imports support at most {max_rows} policies per file. Split the workbook into smaller files, keep the column headers in each, and upload one file at a time."


def extract_xlsx(data: bytes, *, max_pages=100, max_rows=MAX_POLICY_ROWS) -> Extraction:
    max_rows = min(max_rows, MAX_POLICY_ROWS)
    if len(data) > MAX_FILE_BYTES:
        raise ExtractionError("XLSX files must be 2 MB or smaller; split the workbook into smaller files")
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > 1000 or sum(item.file_size for item in infos) > MAX_EXPANDED_BYTES:
                raise ExtractionError("XLSX workbook exceeds the supported expanded size")
            if len({item.filename for item in infos}) != len(infos):
                raise ExtractionError("XLSX contains duplicate archive entries")

            def xml_content(path):
                content = archive.read(path)
                if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
                    raise ExtractionError("XLSX XML declarations are not supported")
                return content

            def xml(path):
                return ET.fromstring(xml_content(path))

            def worksheet_rows(path):
                rows, cells = [], 0
                # Stop before constructing an entire oversized worksheet tree.
                for _, element in ET.iterparse(io.BytesIO(xml_content(path)), events=("end",)):
                    if element.tag == f"{{{NS['s']}}}c":
                        cells += 1
                        if cells > max_rows * 128 + 1000:
                            raise ExtractionError("XLSX worksheet exceeds the supported cell limit; remove unused rows/columns or split the workbook")
                    elif element.tag == f"{{{NS['s']}}}row":
                        rows.append(element)
                        if len(rows) > max_rows * 10 + 100:
                            raise ExtractionError(row_limit_message(max_rows))
                return rows

            strings = []
            if "xl/sharedStrings.xml" in archive.namelist():
                strings = ["".join(n.text or "" for n in item.findall('.//s:t', NS))
                           for item in xml("xl/sharedStrings.xml").findall('s:si', NS)]
            formats, styles = {}, [0]
            if "xl/styles.xml" in archive.namelist():
                style = xml("xl/styles.xml")
                formats = {int(n.attrib['numFmtId']): n.attrib['formatCode'] for n in style.findall('s:numFmts/s:numFmt', NS)}
                styles = [int(n.attrib.get('numFmtId', 0)) for n in style.findall('s:cellXfs/s:xf', NS)]
            workbook = xml("xl/workbook.xml")
            props = workbook.find('s:workbookPr', NS)
            epoch1904 = props is not None and props.attrib.get('date1904') in {'1', 'true'}
            relationships = {n.attrib['Id']: n for n in xml("xl/_rels/workbook.xml.rels")}

            def cell_text(cell):
                if cell is None:
                    return ""
                if cell.find('s:f', NS) is not None or cell.attrib.get('t') in {'e', 'b'}:
                    raise ExtractionError(f"Unsupported formula/error/boolean at {cell.attrib.get('r')}; replace it with a plain value")
                kind = cell.attrib.get('t', 'n')
                if kind == 'inlineStr':
                    return ''.join(n.text or '' for n in cell.findall('.//s:t', NS))
                value = cell.find('s:v', NS)
                raw = value.text or '' if value is not None else ''
                return strings[int(raw)] if kind == 's' and raw else raw

            sheets = workbook.findall('s:sheets/s:sheet', NS)
            if len(sheets) > 10:
                raise ExtractionError("Choose an XLSX workbook with at most 10 worksheets")
            matches = []
            for sheet in sheets:
                rel = relationships[sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']]
                if rel.attrib.get('TargetMode') == 'External':
                    raise ExtractionError("External worksheets are not supported")
                target = rel.attrib['Target']
                path = normpath('xl/' + target) if not target.startswith('/') else target.lstrip('/')
                if not path.startswith('xl/worksheets/'):
                    continue
                rows = worksheet_rows(path)
                for index, row in enumerate(rows[:20]):
                    mapping = {}
                    for cell in row:
                        field = HEADERS.get(normalized(cell_text(cell)))
                        if field:
                            if field in mapping.values():
                                raise ExtractionError("Duplicate XLSX column headers")
                            mapping[re.sub(r'\d', '', cell.attrib['r'])] = field
                    if {'policy_number', 'policy_holder'} <= set(mapping.values()):
                        if sheet.attrib.get('state', 'visible') != 'visible':
                            raise ExtractionError("The policy worksheet must be visible")
                        matches.append((sheet.attrib['name'], rows[index + 1:], mapping))
                        break
            if len(matches) != 1:
                raise ExtractionError("Choose a workbook with exactly one policy worksheet containing Policy Number / PolNum and Policy Holder / CName headers")
            sheet_name, rows, mapping = matches[0]
            records, messages, details = [], [], []
            for row in rows:
                cells = {re.sub(r'\d', '', c.attrib['r']): c for c in row}
                values = PolicyValues(policy_number='PENDING').model_dump()
                values['policy_number'] = ''
                notes = []
                raw = {}
                address_parts = {}
                for col, field in mapping.items():
                    cell = cells.get(col)
                    value = cell_text(cell).strip()
                    raw[field] = value
                    if cell is not None and value and cell.attrib.get('t', 'n') == 'n':
                        number = Decimal(value)
                        if not number.is_finite():
                            raise ExtractionError(f"Invalid numeric cell {cell.attrib['r']}")
                        if field in {'policy_number', 'mobile', 'agent_code', 'address_pin'}:
                            if number != number.to_integral_value() or abs(number) >= 10 ** 15:
                                raise ExtractionError(f"Store identifier {cell.attrib['r']} as text to avoid Excel precision loss")
                            value = format(number, 'f').split('.')[0]
                            fmt = formats.get(styles[int(cell.attrib.get('s', 0))], '')
                            if re.fullmatch('0+', fmt):
                                value = value.zfill(len(fmt))
                        elif field not in DATES:
                            value = format(number, 'f')
                    if field in DATES and value:
                        if cell is not None and cell.attrib.get('t', 'n') == 'n':
                            serial = Decimal(value)
                            if (0 <= serial if epoch1904 else 0 < serial) and serial < 2958466 and not (not epoch1904 and int(serial) == 60):
                                base = date(1904, 1, 1) if epoch1904 else date(1899, 12, 31) if serial < 60 else date(1899, 12, 30)
                                parsed = base + timedelta(days=int(serial))
                            else:
                                parsed = None
                        else:
                            parsed = parse_policy_date(value) or parse_policy_date(value.replace('-', '/'))
                        value = f'{parsed.day:02d}/{parsed.month:02d}/{parsed.year:04d}' if parsed else ''
                        if not parsed:
                            notes.append(f"{field}: invalid date at {col}{row.attrib['r']}; left blank for review. Saved values will be kept.")
                    if field == 'mode' and value:
                        mode = re.sub(r'[\s.-]+', '', value.upper())
                        value = MODES.get(mode, '')
                        if not value:
                            notes.append(f"Unsupported payment mode at {col}{row.attrib['r']}; left blank for review.")
                    if field in ADDRESS_PARTS:
                        address_parts[field] = value
                        continue
                    values[field] = value
                if not values['address']:
                    values['address'] = ', '.join(address_parts[field] for field in ADDRESS_PARTS if address_parts.get(field))
                if not any(raw.values()):
                    continue
                # Totals have no policy identifier; do not create a policy for them.
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}', values['policy_number']) and normalized(cell_text(cells.get('A'))) in {'total', 'grandtotal', 'totals', 'totalpolicies'}:
                    continue
                if len(records) >= max_rows:
                    raise ExtractionError(row_limit_message(max_rows))
                for field in ['policy_holder', 'mode']:
                    if not values[field]:
                        notes.append(f"{field} is blank; review this policy before saving.")
                values['base_premium'] = values['total_premium']
                records.append(values)
                messages.append(notes)
                details.append({'xlsx': {'sheet': sheet_name, 'row': int(row.attrib['r']), 'source_values': raw}})
            if not records:
                raise ExtractionError("No policy rows found in XLSX")
            return Extraction(records, messages, {'policies': len(records)}, details)
    except ExtractionError:
        raise
    except (BadZipFile, KeyError, ValueError, IndexError, ET.ParseError, InvalidOperation, OverflowError, RuntimeError) as exc:
        raise ExtractionError("XLSX cannot be read in the supported Policy List format") from exc
