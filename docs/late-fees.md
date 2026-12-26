# Late fee calculator

Open Actions → Late fee calculator. Enter an installment premium, M/Q/H/Y mode,
FUP date, calculation date and annual rate (default 9.5%). Alternatively, load an
exact policy number to copy its saved total premium, mode and FUP into the form.
Inputs can be adjusted for an estimate. The result includes the last date the
current late-fee estimate applies; it is the day before the next scheduled fee
step. The calculator does not save premiums, advance FUP, mark payments, or
write policy/change history.

The policy register offers a hidden-by-default **Late fees (today)** field. It
uses the calculator's default 9.5% annual rate and displays an estimate only
when the saved premium, recurring payment mode and FUP date are valid. The
estimate assumes all installments from the FUP remain unpaid. The family
calculator applies the same eligibility rule to every policy it loads. Policies
in Maturity, Surrender or Death claim status are excluded from late-fee estimates.
The saved-policy calculator also blocks these statuses. A standalone manual
calculation has no linked policy status and remains available for entered inputs.

The read-only POST /api/v1/late-fees/calculate endpoint requires an approved
account. It accepts premium and annual_rate as decimal strings, canonical mode,
and ISO fup_date/calculation_date. It returns totals, an installment breakdown
and `valid_until_date`. This is the date before the earliest next fee step. At a
0% rate it is `null`, because no future fee step can increase the late-fee amount.
No database migration, new dependency or new secret is required. Deploy the
backend before the frontend using the new endpoint.

## Calculation model

- M/Q/H/Y schedule installments every 1/3/6/12 calendar months. Due dates retain
  the original FUP day and clamp to the due month's end without shifting later
  due dates.
- The FUP installment is included on FUP. It gets one calendar month of grace,
  inclusive, and its first fee step is the next day.
- Later installments are included the day after their due date. Their first fee
  step occurs 15 days after the due date (14 days after inclusion).
- After the first step, each installment gets another step on the date 14 days
  after each monthly anniversary of its own due date. For example, a 28 May FUP
  has an initial step on 29 June, then steps on 12 July, 11 August and 11
  September. A 28 August installment joins on 29 August and starts its fee on
  12 September.
- Each fee step represents one monthly rate period, even when the first two
  steps are only about two weeks apart. The data supplied shows step-trigger
  dates; it does not establish smooth daily accrual between those dates.
- Each installment compounds separately every six fee steps. Capitalize
  premium × annual_rate / 200, rounded to paise, at each completed six-month block.
  For the remaining months, charge current balance × annual_rate / 1200 × months.
  Round each installment's accumulated interest to paise, then sum those fees.
- Add outstanding premiums, then round final payable to the nearest rupee using
  ROUND_HALF_UP. The API also returns the amount before rounding and adjustment.

### Reference output: ₹2,780 premium, 28 May 2026 FUP, quarterly, 9.5%

The table shows the supplied checkpoints for different calculation dates. Premiums
are the total outstanding premiums; payable is rounded to the nearest rupee.

| Calculation date | Outstanding premiums | Late fee | Rounded payable |
| --- | ---: | ---: | ---: |
| 28 May 2026 | ₹2,780.00 | ₹0.00 | ₹2,780.00 |
| 28 June 2026 | ₹2,780.00 | ₹0.00 | ₹2,780.00 |
| 29 June 2026 | ₹2,780.00 | ₹22.01 | ₹2,802.00 |
| 11 July 2026 | ₹2,780.00 | ₹22.01 | ₹2,802.00 |
| 12 July 2026 | ₹2,780.00 | ₹44.02 | ₹2,824.00 |
| 11 August 2026 | ₹2,780.00 | ₹66.03 | ₹2,846.00 |
| 28 August 2026 | ₹2,780.00 | ₹66.03 | ₹2,846.00 |
| 29 August 2026 | ₹5,560.00 | ₹66.03 | ₹5,626.00 |
| 10 September 2026 | ₹5,560.00 | ₹66.03 | ₹5,626.00 |
| 11 September 2026 | ₹5,560.00 | ₹88.03 | ₹5,648.00 |
| 12 September 2026 | ₹5,560.00 | ₹110.04 | ₹5,670.00 |
| 28 September 2026 | ₹5,560.00 | ₹110.04 | ₹5,670.00 |
| 11 October 2026 | ₹5,560.00 | ₹110.04 | ₹5,670.00 |
| 12 October 2026 | ₹5,560.00 | ₹154.06 | ₹5,714.00 |
| 11 November 2026 | ₹5,560.00 | ₹198.08 | ₹5,758.00 |
| 28 November 2026 | ₹5,560.00 | ₹198.08 | ₹5,758.00 |
| 29 November 2026 | ₹8,340.00 | ₹198.08 | ₹8,538.00 |
| 12 December 2026 | ₹8,340.00 | ₹243.13 | ₹8,583.00 |
| 13 December 2026 | ₹8,340.00 | ₹265.14 | ₹8,605.00 |
| 11 January 2027 | ₹8,340.00 | ₹332.22 | ₹8,672.00 |

The selected rate and derived schedule are estimates, not an authoritative
insurer quote.

Premiums must be positive, at most ₹1,000,000,000 with at most two decimal places.
Rates allow 0–100% and four decimal places; the calculation period is at most 1,200
calendar months. Calendar dates must be valid. An impossible saved FUP such as 31/09/2026
is copied unchanged into the form and requires a valid calculator date; its
source policy is never modified or silently corrected. SINGLE is not supported
because it has no recurring installment schedule.

Tests cover every supplied figure, all payment modes, the due-date inclusion
boundary, first/recurring charge dates, compounding, rounding, February and
month-end anchors, API input validation, approval checks and absence of writes.
