"""Synthetic receipts; never include customer data in fixtures."""
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle


def make_fpr(number="000123456", *, due="11/2026", mode="6", dob="30-07-1990", mobile="", nominee="Sample Nominee", watermark=False,
             commencement="15-05-2026", agency="0007123R", premium="0013753"):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, topMargin=40, leftMargin=40, rightMargin=40)
    story = []

    def table(rows, widths):
        item = Table(rows, colWidths=widths)
        item.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .5, colors.black),
                                  ("FONTSIZE", (0, 0), (-1, -1), 8),
                                  ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.extend([item, Spacer(1, 10)])

    table([["First Premium Receipt"]], [500])
    table([["Policy Number", number, "Date of Commencement", commencement],
           ["Name", "Sample Policyholder", "Next Premium Due", due],
           ["Sum Assured", "00300000", "Mode of Prem.", mode],
           ["Installment Prem.", premium, "AB Sum Assured", "999999"]], [125] * 4)
    table([["Proposer", "Life Assured"], ["Name: Proposer Other\nDOB: 01-01-1960", f"Name: Sample Policyholder\nDOB: {dob}"]], [250] * 2)
    table([["Proposal No.", "OTHER123", "Policy Term", "016"],
           ["Proposal Date", "19-05-2026", "Prem. Paying Term", "010"],
           ["Date of Maturity", "15-05-2042", "Clause No.", ""]], [125] * 4)
    table([["Nominee 1", "Nominee 2", "Nominee 3", "Nominee 4"],
           [f"Name: {nominee}\nRelation: Spouse\nShare: 100%", "Name:\nRelation:\nShare: 0%", "Name:\nRelation:\nShare: 0%", "Name:\nRelation:\nShare: 0%"]], [125] * 4)
    table([["Proposer Address", "House 01, Sample Lane"], ["Pin Code", "001234"], ["Mobile No.", mobile]], [250] * 2)
    table([["AGENCY CODE", agency], ["SUPERVISOR CODE", "DIFFERENT123"]], [250] * 2)

    def background(canvas, document):
        if watermark:
            canvas.saveState()
            canvas.setFont("Helvetica", 48)
            canvas.setFillColor(colors.lightgrey)
            canvas.translate(40, 150)
            canvas.rotate(45)
            canvas.drawString(0, 0, "LIC LIC LIC LIC LIC")
            canvas.restoreState()

    doc.build(story, onFirstPage=background)
    return output.getvalue()


def make_fpr_cards(*, borders=True, shift=0, conflicting_risk=False):
    """Text-based rounded-card layout, with no reliable table-cell grid."""
    from reportlab.pdfgen.canvas import Canvas

    output = BytesIO()
    canvas = Canvas(output, pagesize=A4)
    canvas.setFont('Helvetica', 9)

    def text(x, y, value):
        canvas.drawString(x + shift, y, value)

    text(40, 800, 'Branch Address: Branch office, wrong address 999999')
    canvas.setFont('Helvetica', 18)
    text(40, 780, 'FIRST PREMIUM RECEIPT')
    canvas.setFont('Helvetica', 9)
    if borders:
        canvas.roundRect(30 + shift, 595, 255, 150, 6)
        canvas.roundRect(310 + shift, 595, 255, 150, 6)
    rows = [
        ('Policy Number', '000987654', 'Date of Risk', '15-11-2026'),
        ('Name', 'Sample Child', 'Next Premium Due', '05/2027'),
        ('Sum Assured', '00500000', 'Mode of Premium.', 'Half-Yearly'),
        ('Installment Premium.', '0012823', 'AB Sum Assured', '999999'),
    ]
    for index, row in enumerate(rows):
        for x, value in zip([40, 180, 330, 460], row, strict=True):
            text(x, 720 - index * 24, value)
    if conflicting_risk:
        text(40, 590, 'Date of Commencement')
        text(180, 590, '16-11-2026')
    text(100, 550, 'PROPOSER')
    text(400, 550, 'LIFE ASSURED')
    text(40, 530, 'Name: Different Parent')
    text(330, 530, 'Name: Sample Child')
    text(40, 510, 'DOB: 01-01-1970')
    text(330, 510, 'DOB: 29-03-2011')
    for y, row in [(470, ['Proposal No.', 'WRONG123', 'Policy Term', '25']),
                   (450, ['Proposal Date', '23-11-2026', 'Prem. Paying Term', '16']),
                   (430, ['Date of Maturity', '15-11-2051', 'Clause No.', ''])]:
        for x, value in zip([40, 180, 330, 460], row, strict=True):
            text(x, y, value)
    text(40, 380, 'PROPOSER ADDRESS')
    text(330, 380, 'AGENCY CODE')
    text(460, 380, '0007123R')
    text(40, 360, 'House 01, Sample Lane')
    text(330, 360, 'SUPERVISOR CODE')
    text(460, 360, 'WRONG999')
    text(40, 344, 'Sample Town, Punjab')
    text(40, 328, 'Pin Code: 001234')
    text(40, 308, 'Mobile No.')
    text(180, 308, '0001234567')
    text(40, 280, 'NOMINEE 1')
    text(40, 264, 'Name: Sample Nominee')
    text(40, 250, 'Relation: Parent')
    text(40, 200, 'TOTAL AMOUNT RECEIVED: 999999')
    canvas.save()
    return output.getvalue()
