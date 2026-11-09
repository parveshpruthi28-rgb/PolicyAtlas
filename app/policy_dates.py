"""Recognize saved source dates without rewriting their original text."""

import re
from datetime import date


def parse_policy_date(value: str) -> date | None:
    value = value.strip()
    if match := re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})", value):
        day, month, year = map(int, match.groups())
    elif match := re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", value):
        year, month, day = map(int, match.groups())
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None
