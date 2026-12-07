"""Canonical payment-mode codes and recognized source labels."""
import re

PAYMENT_MODES = ("M", "Q", "H", "Y", "SINGLE")
MODE_ALIASES = {
    "M": "M", "MLY": "M", "MONTHLY": "M",
    "Q": "Q", "QLY": "Q", "QUARTERLY": "Q",
    "H": "H", "HLY": "H", "HALFYEARLY": "H", "SEMIANNUAL": "H",
    "SEMIANNUALLY": "H", "SEMIYEARLY": "H",
    "Y": "Y", "YLY": "Y", "YEARLY": "Y", "ANNUAL": "Y", "ANNUALLY": "Y",
    "S": "SINGLE", "SP": "SINGLE", "SINGLE": "SINGLE", "SINGLEPREMIUM": "SINGLE",
}


def canonical_mode(value: str) -> str:
    return MODE_ALIASES.get(re.sub(r"[\s._-]+", "", value).upper(), "")
