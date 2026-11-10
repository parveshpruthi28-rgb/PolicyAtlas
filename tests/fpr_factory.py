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
