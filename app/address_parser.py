"""Address-only extraction for the BLISS Policy Statement table layout."""
import io
import re
from collections import Counter

import pdfplumber

from app.parser import Extraction, ExtractionError
from app.schemas import POLICY_FIELDS

PARSER_VERSION = 'policy-list-address-v1'


def _lines(words):
    lines = []
    for word in sorted(words, key=lambda w: (w['top'], w['x0'])):
        if not lines or abs(word['top'] - lines[-1][0]) > 1:
            lines.append((word['top'], [word]))
        else:
            lines[-1][1].append(word)
    return [(top, ' '.join(w['text'] for w in sorted(group, key=lambda w: w['x0']))) for top, group in lines]


def extract_addresses(data: bytes, *, max_pages=100, max_rows=5000) -> Extraction:
    try:
        return _extract(data, max_pages=max_pages, max_rows=max_rows)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError('Policy List PDF cannot be read; use a digital BLISS Policy Statement PDF') from exc


def _extract(data, *, max_pages, max_rows):
    source = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if not pdf.pages or len(pdf.pages) > max_pages:
            raise ExtractionError(f'PDF must contain between 1 and {max_pages} pages')
        # Reading report totals also populates the expensive page layout cache.
        # Release these preflight pages before starting the row-by-row pass.
        try:
            first = pdf.pages[0].extract_text() or ''
        finally:
            pdf.pages[0].close()
        try:
            last = pdf.pages[-1].extract_text() or ''
        finally:
            pdf.pages[-1].close()
        total = re.search(r'TOTAL POLICIES[^\n]*\n(\d+)\b', first)
        footer = re.search(r'Total Policies:\s*(\d+)\b', last)
        if 'BLISS Mobile Agent Pro' not in first or not total or not footer or total[1] != footer[1]:
            raise ExtractionError('Unsupported report: use the BLISS Policy List / Policy Statement PDF with policy totals')
        for page in pdf.pages:
            try:
                if abs(page.width - 842) > 3 or abs(page.height - 595) > 3:
                    raise ExtractionError('Unsupported Policy List page dimensions')
                words = page.extract_words(x_tolerance=1, y_tolerance=1, extra_attrs=['fontname', 'size'])
                header = next((w for w in words if w['text'] == 'SNo' and abs(w['x0'] - 22.8) < 3), None)
                if not header or any(not any(w['text'] == label and abs(w['x0'] - x) < 3 and abs(w['top'] - header['top']) < 2 for w in words)
                                     for label, x in [('Name', 103.2), ('DOB', 220.6), ('Policy', 279.3), ('Agcode', 338), ('P/T/PP', 455.3)]):
                    raise ExtractionError(f'Unrecognized Policy List columns on page {page.page_number}')
                borders = sorted({round(e['top'], 2) for e in page.horizontal_edges
                                  if abs(e['x0'] - 98.2) < 2 and abs(e['x1'] - 215.6) < 2 and e['top'] > header['top'] + 5})
                for top, bottom in zip(borders, borders[1:], strict=False):
                    if bottom - top < 2:
                        continue  # Adjacent stroke/background edges describe the same border.
                    block = [w for w in words if top < w['top'] < bottom - 1]
                    serials = [w['text'] for w in block if 20 <= w['x0'] < 39.6]
                    policies = [w for w in block if 274.3 <= w['x0'] < 333]
                    if len(serials) != 1 or not serials[0].isdigit() or len(policies) != 1 or not re.fullmatch(r'[0-9*]+', policies[0]['text']):
                        raise ExtractionError(f'Cannot identify a policy row on page {page.page_number}')
                    name = [w for w in block if 98.2 <= w['x0'] < 215.6 and 'Bold' in w['fontname'] and abs(w['size'] - 8) < .2]
                    name_bottom = max((w['top'] for w in name), default=policies[0]['top'])
                    # The template reserves a 7pt mobile line below the bold name,
                    # then prints the postal address in 7pt regular text.
                    contact = [w for w in block if 98.2 <= w['x0'] < 215.6 and w['top'] > name_bottom + 13
                               and 'Bold' not in w['fontname'] and abs(w['size'] - 7) < .2]
                    address = []
                    for _, line in _lines(contact):
                        if '@' in line:
                            break  # Email (including any wrapped continuation) follows the address.
                        if re.fullmatch(r'(?:0|\+?[0-9][0-9 ()+.-]{8,}[A-Za-z]*)', line):
                            continue  # A trailing contact value; six-digit postal codes stay intact.
                        address.append(line)
                    source.append({'policy_number': policies[0]['text'], 'address': ' '.join(address),
                                   'serial': int(serials[0]), 'page': page.page_number})
                    if len(source) > max_rows:
                        raise ExtractionError(f'PDF exceeds {max_rows} policy rows')
            finally:
                # Keep extracted text/provenance, not every page's characters,
                # geometry, and text maps. Also release the cache on rejection.
                page.close()
    if len(source) != int(total[1]) or [s['serial'] for s in source] != list(range(1, int(total[1]) + 1)):
        raise ExtractionError('Policy List row count or sequence does not match the report total')
    # Collapse identical repeats; keep differing addresses as separate selectable
    # rows so review must skip all but one candidate for a policy.
    grouped = {}
    for item in source:
        grouped.setdefault((item['policy_number'], item['address']), []).append(item)
    counts = Counter(number for number, _ in grouped)
    rows, warnings, details = [], [], []
    for (number, address), sources in grouped.items():
        rows.append({**dict.fromkeys(POLICY_FIELDS, ''), 'policy_number': number, 'address': address})
        warnings.append((['Different addresses for this policy occur in the PDF; apply at most one row.'] if counts[number] > 1 else [])
                        + ([] if address else ['No postal address found; this row will be skipped.']))
        details.append({'address_sources': sources})
    return Extraction(rows, warnings, {'source_rows': len(source), 'policies': len(rows)}, details)
