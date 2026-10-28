from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from app.parser import TABLE_FIELDS


def make_pdf(records: list[dict[str, str]], *, totals_adjustment: int = 0,
             neft_issued: str | None = None, wrap_contacts: bool = False) -> bytes:
    """A synthetic report in the supported layout, containing no personal data."""
    output = BytesIO()
    canvas = Canvas(output, pagesize=(841.92, 595.32), invariant=True)
    canvas.setFont("Helvetica", 8)
    headers = [
        "F.Code",
        "Name of Policy Holder",
        "D.O.B.",
        "Policy No.",
        "Com. Date",
        "FUP Date",
        "Plan",
        "Term",
        "PPT",
        "Sum Assd.",
        "B.Prem",
        "T.Prem",
        "Md.",
        "Nominee",
        "NEFT",
        "Mat. Date",
        "Ag. Cd.",
    ]
    positions = [15, 54, 169, 220, 270, 322, 378, 404, 427, 455, 505, 554, 590, 604, 663, 692, 742]
    for header, x in zip(headers, positions, strict=True):
        if header == "Md.":
            x = 586
        canvas.drawString(x, 550, header)
    for index, values in enumerate(records):
        y = 530 - index * 32
        for field, x in zip(TABLE_FIELDS, positions, strict=True):
            canvas.drawString(x, y, values.get(field, ""))
        continuation = f"{values.get('address', '')}, email-{values.get('email', '')},"
        if wrap_contacts:
            canvas.drawString(54, y - 22, f"Mobile-{values.get('mobile', '')}")
        else:
            continuation += f" Mobile-{values.get('mobile', '')}"
        canvas.drawString(54, y - 12, continuation)
        if neft_issued is not None:
            for x, value in [(627, "ISSUED"), (661.6, "ON"), (676.8, neft_issued)]:
                canvas.drawString(x, y - 12, value)
    totals = [
        sum(int(r.get(field, "0")) for r in records)
        for field in ("sum_assured", "base_premium", "total_premium")
    ]
    totals[0] += totals_adjustment
    canvas.drawString(
        100, 100, f"Total no. of Policies {len(records)} {' '.join(map(str, totals))}"
    )
    canvas.drawString(100, 80, "When someone depends on you, you can depend on life insurance")
    canvas.save()
    return output.getvalue()


def example(number: str = "000000001", **overrides) -> dict[str, str]:
    return {
        "policy_number": number,
        "f_code": "F001",
        "policy_holder": "EXAMPLE PERSON",
        "date_of_birth": "01/02/1990",
        "commencement_date": "03/04/2025",
        "fup_date": "03/04/2026",
        "plan": "007",
        "term": "015",
        "ppt": "010",
        "sum_assured": "001000",
        "base_premium": "00100",
        "total_premium": "00100",
        "mode": "Y",
        "nominee": "",
        "neft": "",
        "maturity_date": "03/04/2040",
        "agent_code": "0084213R",
        "address": "Example Street",
        "email": "",
        "mobile": "+910000000000",
        **overrides,
    }
