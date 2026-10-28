"""Synthetic BLISS Policy List documents, without private source records."""
from io import BytesIO

from reportlab.pdfgen.canvas import Canvas


def address_row(number='000001', **values):
    return {'policy_number': number, 'name': 'SAMPLE PERSON', 'mobile': '0001234567',
            'address': ['S/O Sample Parent', '12 Example Street', '152123'],
            'email': 'sample@example.test', **values}


def make_address_pdf(rows, *, per_page=6, total_adjustment=0):
    output = BytesIO()
    canvas = Canvas(output, pagesize=(842, 595), invariant=True)

    def text(x, top, value, size=7, bold=False):
        canvas.setFont('Helvetica-Bold' if bold else 'Helvetica', size)
        canvas.drawString(x, 595 - top - size * .793, value)

    for start in range(0, len(rows), per_page):
        if start == 0:
            text(30, 30, 'Policy Statement', 15, True)
            text(30, 58, 'BLISS Mobile Agent Pro')
            text(27, 88, 'TOTAL POLICIES TOTAL SUM ASSURED TOTAL PREMIUM')
            text(27, 96, str(len(rows) + total_adjustment))
            header, border = 118, 128.5
        else:
            header, border = 22.5, 33
        for label, x in [('SNo', 22.8), ('Family', 44.6), ('Name', 103.2), ('DOB', 220.6),
                         ('Policy', 279.3), ('Agcode', 338), ('Com.Date', 396.7), ('P/T/PP', 455.3)]:
            text(x, header, label, bold=True)
        canvas.line(98.2, 595-border, 215.6, 595-border)
        for index, row in enumerate(rows[start:start+per_page], start+1):
            top = border + 7.7
            text(24, top, str(index))
            text(279.3, top, row['policy_number'], 8)
            text(103.2, top, row['name'], 8, True)
            text(103.2, top+7.7, row['mobile'])
            for line, address in enumerate(row['address']):
                text(103.2, top+14.7+line*7, address)
            if row['email']:
                text(103.2, top+14.7+len(row['address'])*7, row['email'])
            border += 65
            canvas.line(98.2, 595-border, 215.6, 595-border)
        if start+per_page >= len(rows):
            text(20, border+15, f'Total Policies: {len(rows)}')
        canvas.showPage()
    canvas.save()
    return output.getvalue()
