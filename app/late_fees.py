"""Read-only late-fee estimates using the supplied installment/month-end model."""
from bisect import bisect_right
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext

MODE_MONTHS = {'M': 1, 'Q': 3, 'H': 6, 'Y': 12}
CENT = Decimal('.01')


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def add_months(original: date, months: int) -> date:
    year, month = divmod(original.year * 12 + original.month - 1 + months, 12)
    month += 1
    if year > 9999:
        raise ValueError('The date falls outside the supported calendar range.')
    return date(year, month, min(original.day, monthrange(year, month)[1]))


def cutoff(year: int, month: int) -> date:
    # A missing February 29 rolls forward to March 1, matching the example.
    return date(year, month, 1) + timedelta(days=28)


def installment_interest(premium: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    with localcontext() as context:
        context.prec = 80
        balance = premium
        for _ in range(months // 6):
            balance += money(balance * annual_rate / 200)
        return money(balance - premium + balance * annual_rate / 1200 * (months % 6))


def calculate_late_fees(*, premium: Decimal, mode: str, fup_date: date,
                        calculation_date: date, annual_rate: Decimal) -> dict:
    if mode not in MODE_MONTHS:
        raise ValueError('Choose M, Q, H or Y payment mode.')
    if calculation_date < fup_date:
        raise ValueError('Calculation date must be on or after the FUP date.')
    months = (calculation_date.year - fup_date.year) * 12 + calculation_date.month - fup_date.month
    if months > 1200:
        raise ValueError('Choose a calculation period of 100 years or less.')
    grace_end = add_months(fup_date, 1)
    first_charge = grace_end + timedelta(days=1)
    events = []
    for offset in range(months + 1):
        month = add_months(fup_date.replace(day=1), offset)
        events.append(cutoff(month.year, month.month))
    event_count = bisect_right(events, calculation_date)
    rows = []
    for index in range(months // MODE_MONTHS[mode] + 1):
        due = add_months(fup_date, index * MODE_MONTHS[mode])
        included = due if index == 0 else due + timedelta(days=1)
        if included > calculation_date:
            continue
        # Initial FUP gets a full calendar-month grace period. Later arrears
        # start interest the day after their due month's cutoff (29th/30th).
        starts = first_charge if index == 0 else max(included, cutoff(due.year, due.month) + timedelta(days=1))
        charged_months = 0
        if calculation_date > grace_end and calculation_date >= starts:
            charged_months = 1 + event_count - bisect_right(events, starts)
        interest = installment_interest(premium, annual_rate, charged_months)
        with localcontext() as context:
            context.prec = 80
            amount = premium + interest
        rows.append({'installment': index + 1, 'due_date': due.isoformat(),
                     'included_from': included.isoformat(), 'interest_starts': starts.isoformat(),
                     'interest_months': charged_months, 'premium': f'{premium:.2f}',
                     'late_fee': f'{interest:.2f}',
                     'amount': f'{amount:.2f}'})
    with localcontext() as context:
        context.prec = 80
        fees = sum((Decimal(row['late_fee']) for row in rows), Decimal(0))
        premiums = premium * len(rows)
        unrounded = premiums + fees
        payable = unrounded.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        return {'premium': f'{premium:.2f}', 'mode': mode, 'annual_rate': str(annual_rate),
                'fup_date': fup_date.isoformat(), 'calculation_date': calculation_date.isoformat(),
                'grace_end': grace_end.isoformat(), 'installment_count': len(rows),
                'premium_total': f'{premiums:.2f}', 'late_fee': f'{fees:.2f}',
                'unrounded_total': f'{unrounded:.2f}', 'total_payable': f'{payable:.2f}',
                'rounding_adjustment': f'{payable - unrounded:.2f}', 'installments': rows,
                'model': 'month-end-half-yearly-v1'}
