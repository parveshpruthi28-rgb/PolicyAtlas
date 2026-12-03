"""Synthetic commission bills; no user records are embedded in test fixtures."""

from decimal import Decimal
from io import BytesIO

from reportlab.pdfgen.canvas import Canvas


def commission_row(number="000000001", **overrides):
    return {
        "name": "SAMPLE PERSON", "policy": number, "plan": "0836", "term": "015",
        "due": "28/08/2026", "risk": "28/06/2018", "premium": "002283.00",
        "cbo": "B033", "adjustment": "28/08/2026", "commission": "114.15", **overrides,
    }


def make_commission_pdf(rows, *, per_page=30, total_adjustment=0, page_adjustment=0, agent_code=None,
                        separate_grand_total=False):
    output = BytesIO()
    canvas = Canvas(output, pagesize=(595.28, 841.89), invariant=True)
    columns = [20, 43, 176, 227, 267, 323, 379, 410, 469, 537]
    headers = ["S.No", "PH Name", "PolicyNo", "Pln/Tm", "DueDt", "Risk Date", "CBO", "Adj.Date", "Premium", "Commn."]
    total = sum((Decimal(row["premium"].replace(",", "")) for row in rows), Decimal(0))
    for start in range(0, len(rows), per_page):
        page_rows = rows[start:start + per_page]
        canvas.setFont("Helvetica", 7)
        code = agent_code[start // per_page] if isinstance(agent_code, list) else agent_code
        if code is not None:
            canvas.drawString(20, 830, f"Agent Code : {code}")
        canvas.drawString(20, 810, "Agency Commission - Summary")
        canvas.drawString(20, 796, "1 First Year Premium and Commission 9999999 9999999")
        canvas.drawString(20, 776, "Agency Commission - Details (annexure-A)")
        for x, label in zip(columns, headers, strict=True):
            canvas.drawString(x, 758, label)
        for index, row in enumerate(page_rows, start + 1):
            values = [str(index), row["name"], row["policy"], f"{row['plan']}-{row['term']}",
                      row["due"], row["risk"], row["cbo"], row["adjustment"], row["premium"], row["commission"]]
            for x, value in zip(columns, values, strict=True):
                canvas.drawString(x, 738 - (index - start - 1) * 18, value)
        subtotal = sum((Decimal(r["premium"].replace(",", "")) for r in page_rows), Decimal(0))
        canvas.drawString(20, 120, f"Page Total Premium : {subtotal + page_adjustment:,.2f} Commission : 9999999.00")
        if start + per_page >= len(rows) and not separate_grand_total:
            canvas.drawString(20, 100, f"Grand Total Premium : {total + total_adjustment:,.2f} Commission : 9999999.00")
        canvas.drawString(20, 80, f"( Page No : {start // per_page + 1} | TEST ) Batch : Test")
        canvas.showPage()
    if separate_grand_total:
        canvas.setFont("Helvetica", 7)
        canvas.drawString(20, 810, f"Grand Total Premium : {total + total_adjustment:,.2f} Commission : 9999999.00")
        canvas.drawString(20, 790, "( Page No : 2 | TEST ) Batch : Test")
        canvas.showPage()
    canvas.save()
    return output.getvalue()
