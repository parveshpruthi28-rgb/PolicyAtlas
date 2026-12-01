"""Synthetic, minimal XLSX fixtures with no customer information."""
import io
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZipFile

HEADERS = ['SNo', 'Family Code', 'Policy Holder', 'DOB', 'Mobile', 'Email', 'Address', 'Policy Number',
           'Agency Code', 'Commecement Date', 'Plan', 'Term', 'PPT', 'Sum Assured', 'Mode', 'FUP Date', 'Premium', 'Nominee']
ABBREVIATED_HEADERS = ['id', 'PolCode', 'PolNum', 'FamCode', 'CName', 'DOC', 'DOM', 'FUP',
                       'Plan', 'SA', 'Term', 'PPT', 'Mode', 'Prem', 'PreTax', 'Nom', 'NomRel',
                       'Agent', 'Status', 'Add1', 'add2', 'Add3', 'PIN', 'Mob', 'Tel', 'Mail',
                       'DOB', 'FupNew', 'FupOld', 'FullName', 'PremiumFull', 'NEFT', 'PolDOB']


def record(number='000123456', **changes):
    return {'SNo': '1', 'Family Code': 'SOURCE-FAMILY', 'Policy Holder': 'Sample Person', 'DOB': '03-02-1980',
            'Mobile': '0012345678', 'Email': 'sample@example.test', 'Address': 'House 01', 'Policy Number': number,
            'Agency Code': '0007', 'Commecement Date': '15/05/2026', 'Plan': '0936', 'Term': '025', 'PPT': '015',
            'Sum Assured': '00300000', 'Mode': 'M', 'FUP Date': '15/11/2026', 'Premium': '001234.50', 'Nominee': 'Sample Nominee', **changes}


def abbreviated_record(number='000123456', **changes):
    return {'id': 1, 'PolCode': 'INTERNAL-KEY', 'PolNum': number, 'FamCode': 'SOURCE-FAMILY',
            'CName': 'Sample Person', 'DOC': '15/05/2026', 'DOM': '15/05/2051', 'FUP': '15/11/2026',
            'Plan': '0936', 'SA': '00300000', 'Term': '025', 'PPT': '015', 'Mode': 'Half-Yearly',
            'Prem': '001234.50', 'PreTax': '9999', 'Nom': 'Sample Nominee', 'NomRel': 'Spouse',
            'Agent': '0007', 'Status': 'Closed', 'Add1': 'House 01', 'add2': 'Example Road',
            'Add3': 'Example City', 'PIN': '001234', 'Mob': '0012345678', 'Tel': '987654321',
            'Mail': 'sample@example.test', 'DOB': '03-02-1980', 'FupNew': '01/01/2030',
            'FupOld': '01/01/2020', 'FullName': 'DIFFERENT NAME', 'PremiumFull': '8888',
            'NEFT': 'Y', 'PolDOB': '01/01/1990', **changes}


def make_xlsx(rows=None, *, headers=None, extra_sheet=False, epoch1904=False, padded_id=False):
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    relns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    headers = HEADERS if headers is None else headers
    rows = [record()] if rows is None else rows
    sheet = Element('worksheet', xmlns=ns)
    data = SubElement(sheet, 'sheetData')
    for i, values in enumerate([['Policy List'], [], [], [], headers, *[[r.get(h, '') for h in headers] for r in rows], ['Total Policies:', str(len(rows))]], 1):
        row = SubElement(data, 'row', r=str(i))
        for j, value in enumerate(values):
            if value == '' or value is None:
                continue
            column, number = '', j + 1
            while number:
                number, digit = divmod(number - 1, 26)
                column = chr(65 + digit) + column
            cell = SubElement(row, 'c', r=f'{column}{i}')
            if i >= 6 and j < len(headers) and headers[j] in {'Policy Number', 'PolNum'} and padded_id:
                cell.set('s', '1')
            if isinstance(value, tuple):
                SubElement(cell, 'f').text = value[0]
                SubElement(cell, 'v').text = value[1]
            elif isinstance(value, (int, float)):
                SubElement(cell, 'v').text = str(value)
            else:
                cell.set('t', 'inlineStr')
                SubElement(SubElement(cell, 'is'), 't').text = str(value)
    workbook = Element('workbook', xmlns=ns)
    SubElement(workbook, 'workbookPr', date1904='1' if epoch1904 else '0')
    sheets = SubElement(workbook, 'sheets')
    SubElement(sheets, 'sheet', name='Policy List Report', sheetId='1', attrib={f'{{{relns}}}id': 'rId1'})
    if extra_sheet:
        SubElement(sheets, 'sheet', name='Another List', sheetId='2', attrib={f'{{{relns}}}id': 'rId2'})
    output = io.BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>')
        archive.writestr('xl/workbook.xml', tostring(workbook))
        archive.writestr('xl/worksheets/sheet1.xml', tostring(sheet))
        archive.writestr('xl/styles.xml', '<styleSheet xmlns="'+ns+'"><numFmts count="1"><numFmt numFmtId="164" formatCode="000000000"/></numFmts><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="164"/></cellXfs></styleSheet>')
        rels = Element('Relationships', xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
        SubElement(rels, 'Relationship', Id='rId1', Target='worksheets/sheet1.xml', Type=relns+'/worksheet')
        if extra_sheet:
            archive.writestr('xl/worksheets/sheet2.xml', tostring(sheet))
            SubElement(rels, 'Relationship', Id='rId2', Target='worksheets/sheet2.xml', Type=relns+'/worksheet')
        archive.writestr('xl/_rels/workbook.xml.rels', tostring(rels))
    return output.getvalue()
