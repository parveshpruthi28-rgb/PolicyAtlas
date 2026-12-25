"""Read-only late-fee estimates using installment-specific charge dates."""
import re
from calendar import monthrange
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from fractions import Fraction

from app.policy_dates import parse_policy_date

MODE_MONTHS = {'M': 1, 'Q': 3, 'H': 6, 'Y': 12}
CENT = Decimal('.01')
DEFAULT_ANNUAL_RATE = Decimal('9.5')
_PREMIUM_TEXT = re.compile(
    r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]+)?"
)
_MODE_ALIASES = {
    'M': 'M', 'MLY': 'M', 'MONTHLY': 'M',
    'Q': 'Q', 'QLY': 'Q', 'QUARTERLY': 'Q',
    'H': 'H', 'HLY': 'H', 'HALFYEARLY': 'H', 'HALFANNUAL': 'H',
    'SEMIANNUAL': 'H', 'SEMIANNUALLY': 'H',
    'Y': 'Y', 'YLY': 'Y', 'YEARLY': 'Y', 'ANNUAL': 'Y', 'ANNUALLY': 'Y',
}


def money(value):
    exact = Fraction(value)
    numerator, denominator = exact.numerator, exact.denominator
    sign = -1 if numerator < 0 else 1
    cents, remainder = divmod(abs(numerator) * 100, denominator)
    if remainder * 2 >= denominator:
        cents += 1
    return Decimal(sign * cents).scaleb(-2)


def add_months(original: date, months: int) -> date:
    year, month = divmod(original.year * 12 + original.month - 1 + months, 12)
    month += 1
    if year > 9999:
        raise ValueError('The date falls outside the supported calendar range.')
    return date(year, month, min(original.day, monthrange(year, month)[1]))


def installment_interest(premium: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    with localcontext() as context:
        context.prec = 80
        balance = premium
        for _ in range(months // 6):
            balance += money(Fraction(balance) * Fraction(annual_rate) / 200)
        remaining_interest = (Fraction(balance) * Fraction(annual_rate)
                              * (months % 6) / 1200)
        return money(Fraction(balance - premium) + remaining_interest)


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
    rows = []
    next_fee_dates = []
    for index in range(months // MODE_MONTHS[mode] + 1):
        due = add_months(fup_date, index * MODE_MONTHS[mode])
        included = due if index == 0 else due + timedelta(days=1)
        if included > calculation_date:
            continue
        # The first installment gets one calendar month of grace. Its first
        # charge is the next day; later charge steps are 14 days after each
        # monthly anniversary of FUP. Later installments join the payable
        # amount the day after their due date and get their first fee 15 days
        # after that due date, then follow the same monthly-anniversary rule.
        starts = first_charge if index == 0 else due + timedelta(days=15)
        charged_months = 0
        if calculation_date >= starts:
            charged_months = 1
            recurring_index = 1
            while True:
                recurring_charge = add_months(due, recurring_index) + timedelta(days=14)
                if recurring_charge > calculation_date:
                    break
                charged_months += 1
                recurring_index += 1
        if annual_rate > 0:
            try:
                next_fee = (starts if charged_months == 0 else
                            add_months(due, charged_months) + timedelta(days=14))
            except (OverflowError, ValueError):
                next_fee = None
            if next_fee is not None and next_fee > calculation_date:
                next_fee_dates.append(next_fee)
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
        valid_until = min(next_fee_dates) - timedelta(days=1) if next_fee_dates else None
        return {'premium': f'{premium:.2f}', 'mode': mode, 'annual_rate': str(annual_rate),
                'fup_date': fup_date.isoformat(), 'calculation_date': calculation_date.isoformat(),
                'grace_end': grace_end.isoformat(), 'installment_count': len(rows),
                'premium_total': f'{premiums:.2f}', 'late_fee': f'{fees:.2f}',
                'unrounded_total': f'{unrounded:.2f}', 'total_payable': f'{payable:.2f}',
                'rounding_adjustment': f'{payable - unrounded:.2f}',
                'valid_until_date': valid_until.isoformat() if valid_until else None,
                'installments': rows,
                'model': 'installment-days-half-yearly-v2'}


def attach_late_fee_estimates(policies: list[dict], *, today: date) -> None:
    """Attach today's read-only default-rate estimate where saved inputs are usable."""
    for policy in policies:
        values = policy['values']
        raw_premium = values.get('total_premium', '').strip()
        raw_mode = values.get('mode', '').strip().upper()
        raw_fup = values.get('fup_date', '')
        mode = _MODE_ALIASES.get(re.sub(r'[\s_-]+', '', raw_mode))
        fup_date = parse_policy_date(raw_fup)
        try:
            next_fup = add_months(fup_date, MODE_MONTHS[mode]) if fup_date and mode else None
        except ValueError:
            next_fup = None
        policy['next_fup_date'] = next_fup.isoformat() if next_fup else None
        estimate = None
        if _PREMIUM_TEXT.fullmatch(raw_premium) and mode and fup_date:
            try:
                premium = Decimal(raw_premium.replace(',', ''))
                if (premium.is_finite() and Decimal(0) < premium <= Decimal('1000000000')
                        and premium.quantize(CENT) == premium):
                    if fup_date > today:
                        valid_until = add_months(fup_date, 1)
                        estimate = {
                            'amount': '0.00', 'as_of_date': today.isoformat(),
                            'installment_count': 0, 'unpaid_premium_total': '0.00',
                            'total_payable': '0.00', 'valid_until_date': valid_until.isoformat(),
                        }
                        policy['late_fee_today'] = estimate
                        continue
                    result = calculate_late_fees(
                        premium=premium, mode=mode, fup_date=fup_date,
                        calculation_date=today, annual_rate=DEFAULT_ANNUAL_RATE,
                    )
                    estimate = {
                        'amount': result['late_fee'],
                        'as_of_date': today.isoformat(),
                        'installment_count': result['installment_count'],
                        'unpaid_premium_total': result['premium_total'],
                        'total_payable': result['total_payable'],
                        'valid_until_date': result['valid_until_date'],
                    }
            except (InvalidOperation, OverflowError, ValueError):
                estimate = None
        policy['late_fee_today'] = estimate


def late_fee_summary(policies: list[dict]) -> dict:
    estimates = [policy['late_fee_today'] for policy in policies if policy.get('late_fee_today')]
    late_fee_total = sum((Decimal(item['amount']) for item in estimates), Decimal(0))
    payable_total = sum((Decimal(item['total_payable']) for item in estimates), Decimal(0))
    return {
        'installment_count': sum(item['installment_count'] for item in estimates),
        'late_fee_total': f'{late_fee_total:.2f}',
        'estimated_payable_total': f'{payable_total:.2f}',
        'unavailable_count': len(policies) - len(estimates),
    }
