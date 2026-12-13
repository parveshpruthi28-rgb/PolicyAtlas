# Late fee calculator

Open Actions → Late fee calculator. Enter an installment premium, M/Q/H/Y mode,
FUP date, calculation date and annual rate (default 9.5%). Alternatively, load an
exact policy number to copy its saved total premium, mode and FUP into the form.
Inputs can be adjusted for an estimate. The calculator does not save premiums,
advance FUP, mark payments, or write policy/change history.

The read-only POST /api/v1/late-fees/calculate endpoint requires an approved
account. It accepts premium and annual_rate as decimal strings, canonical mode,
and ISO fup_date/calculation_date. It returns totals and an installment breakdown.
No database migration, new dependency or new secret is required. Deploy the
backend before the frontend using the new endpoint.

## Calculation model

- All four modes use one calendar month of initial grace, as requested. Grace
  includes its final day; the first interest charge is on the following day.
- The initial installment is included on FUP itself. Subsequent installments are
  included the day after their scheduled due date. Intervals are 1/3/6/12 months.
- Scheduled dates retain the original FUP day, clamped to the due month's end;
  February clamping does not permanently change subsequent scheduled days.
- Existing charged installments gain another interest month at each 29th cutoff.
  A new installment first attracts interest the day after its due month's cutoff.
  All interest remains suppressed until the original FUP grace period ends.
- A missing February 29 rolls to 1 March, matching the supplied quarterly example.
  The corresponding new-installment first charge is 2 March. This monthly
  February extension and other month-end cases are explicit model assumptions
  shown in the UI, not insurer-verified rules.
- A first charge coinciding with a cutoff counts as one month, not two.
- Each installment compounds separately every six charged months. Capitalize
  premium × annual_rate / 200, rounded to paise, at each completed six-month block.
  For the remaining months, charge current balance × annual_rate / 1200 × months.
  Round each installment's accumulated interest to paise, then sum those fees.
- Add outstanding premiums, then round final payable to the nearest rupee using
  ROUND_HALF_UP. The API also returns the amount before rounding and adjustment.

This model reproduces all 32 supplied quarterly examples for a 15 June 2026 FUP,
₹7,312 premium and 9.5% rate, through 30 June 2027 (₹2,061.93 fee / ₹38,622 payable).
Monthly mode's one-month grace is intentional; it is not a generic statement of
insurance-product grace periods. The selected rate and this derived model are
used for an estimate, not an authoritative insurer quote.

Premiums must be positive, at most ₹1,000,000,000 with at most two decimal places.
Rates allow 0–100% and four decimal places; the calculation period is at most 1,200
calendar months. Calendar dates must be valid. An impossible saved FUP such as 31/09/2026
is copied unchanged into the form and requires a valid calculator date; its
source policy is never modified or silently corrected. SINGLE is not supported
because it has no recurring installment schedule.

Tests cover every supplied figure, all payment modes, the due-date inclusion
boundary, first/recurring charge dates, compounding, rounding, February and
month-end anchors, API input validation, approval checks and absence of writes.
