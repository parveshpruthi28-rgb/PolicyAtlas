"""Resolve commission FUP values without changing extracted source text."""

from calendar import monthrange

from app.commission_parser import parse_date
from app.models import Policy
from app.policy_dates import parse_policy_date

MODE_MONTHS = {"M": 1, "MLY": 1, "Q": 3, "QLY": 3, "H": 6, "HLY": 6, "Y": 12, "YLY": 12}


def commission_candidate(values: dict) -> dict:
    incoming = dict(values)
    # Earlier parser versions staged Tm as term. Pending imports must use the
    # corrected mapping too; original source rows remain untouched for history.
    if not incoming["ppt"] and incoming["term"]:
        incoming["ppt"] = incoming["term"]
    incoming["term"] = ""
    return incoming


def commission_values(values: dict, details: dict, policy: Policy | None) -> tuple[dict, list[str], dict]:
    incoming = commission_candidate(values)
    due = values["fup_date"]
    adjustment = details.get("selected_adjustment_date")
    mode = policy.mode if policy else ""
    warnings = []
    if not incoming["agent_code"]:
        if policy:
            incoming["agent_code"] = policy.agent_code
        if "agent_code_headers" not in details:
            warnings.append("Agent code was not extracted by this older import. Existing agent codes are kept; re-upload the PDF to read its header.")
    if policy is None:
        incoming["fup_date"] = ""
        reason = "New policy has no saved payment mode. FUP is left blank; source DueDt is retained for reference."
        warnings.append(reason)
    else:
        incoming["term"] = policy.term
        incoming["fup_date"] = policy.fup_date
        if adjustment is None:
            reason = "Adj.Date was not retained by this older import. FUP is unchanged; re-upload the PDF to evaluate the new rule."
            warnings.append(reason)
        elif not adjustment:
            reason = "Adj.Date is blank for the selected source row. FUP is unchanged."
        elif mode.strip().upper() not in MODE_MONTHS:
            reason = f"Payment mode {mode!r} is missing or unsupported. FUP is unchanged."
            warnings.append(reason)
        else:
            months = MODE_MONTHS[mode.strip().upper()]
            try:
                parse_date(adjustment)
                date = parse_date(due)
                year, month = divmod(date.year * 12 + date.month - 1 + months, 12)
                month += 1
                day = min(date.day, monthrange(year, month)[1])
                candidate = date.replace(year=year, month=month, day=day)
                saved_date = parse_policy_date(policy.fup_date or "")
                if (policy.fup_date or "").strip() and saved_date is None:
                    reason = "Saved FUP date format is unrecognized. FUP is unchanged; correct it manually."
                    warnings.append(reason)
                elif saved_date is not None and (saved_date.year, saved_date.month) >= (year, month):
                    reason = f"Saved FUP {policy.fup_date} month/year is equal to or later than calculated FUP {candidate.strftime("%d/%m/%Y")} (DueDt {due} + {months} month(s)). FUP is unchanged."
                else:
                    if saved_date is not None:
                        day = min(saved_date.day, monthrange(year, month)[1])
                        candidate = candidate.replace(day=day)
                    incoming["fup_date"] = candidate.strftime("%d/%m/%Y")
                    reason = f"Adj.Date is present: DueDt {due} + {months} month(s), using saved payment mode {mode}; preserving the saved FUP day when available (clamped to month end)."
            except ValueError:
                reason = "The commission date cannot be used to calculate FUP. FUP is unchanged."
                warnings.append(reason)
    effective = incoming["fup_date"]
    return incoming, warnings, {
        "source_due_date": due, "adjustment_date": adjustment, "payment_mode": mode,
        "effective_fup_date": effective, "reason": reason,
    }
