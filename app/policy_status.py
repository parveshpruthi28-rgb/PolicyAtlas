"""Current business status, separate from whether a register row is archived."""

import re
from calendar import monthrange
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.policy_dates import parse_policy_date

STATUS_LABELS = {
    "active": "Active", "fully_paid_up": "Fully paid up", "maturity": "Maturity",
    "lapsed": "Lapsed", "surrender": "Surrender", "death_claim": "Death claim",
}


def current_date() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def anniversary(start: date | None, years: str) -> date | None:
    value = years.strip()
    if start is None or not re.fullmatch(r"[0-9]{1,4}", value):
        return None
    duration = int(value)
    if not duration or start.year + duration > 9999:
        return None
    year = start.year + duration
    return start.replace(year=year, day=min(start.day, monthrange(year, start.month)[1]))


def calculate_status(values: dict, manual_status: str | None = None, *, today: date | None = None) -> dict:
    today = today or current_date()
    start = parse_policy_date(values.get("commencement_date", ""))
    term_end = anniversary(start, values.get("term", ""))
    premium_end = anniversary(start, values.get("ppt", ""))
    # Calendar-month subtraction, including month-end and leap-year clamping.
    month_index = today.year * 12 + today.month - 1 - 6
    year, month = divmod(month_index, 12)
    cutoff = today.replace(year=year, month=month + 1, day=min(today.day, monthrange(year, month + 1)[1])) if year >= 1 else date.min
    fup = parse_policy_date(values.get("fup_date", ""))
    code = "active"
    reason = "No completed term or FUP more than six months overdue was established from the available values."
    if manual_status in {"surrender", "death_claim"}:
        code, reason = manual_status, "Manually selected. Choose Automatic to resume date-based status."
    elif term_end and today >= term_end:
        code, reason = "maturity", f"Policy term completed on {term_end:%d/%m/%Y}."
    elif term_end and premium_end and premium_end < term_end and premium_end <= today < term_end:
        code, reason = "fully_paid_up", f"Premium-paying term completed on {premium_end:%d/%m/%Y}; policy term ends on {term_end:%d/%m/%Y}."
    elif fup and fup < cutoff:
        code, reason = "lapsed", f"FUP is before the six-month cutoff of {cutoff:%d/%m/%Y}."
    return {"status": code, "status_label": STATUS_LABELS[code], "status_reason": reason,
            "status_as_of": today.isoformat()}
