# Policy status

The **Status** column replaces **Record** in the policy tables and Family View.
Policy details and Due List policy PDFs display the same business status. An
archived record retains its business status; **Archived** appears separately in
the app. Archiving and restoring remain register-management actions.

## Rules, in priority order

1. **Surrender** or **Death claim**: a saved manual choice overrides all dates.
2. **Maturity**: today is on or after commencement date plus the policy **Term**.
3. **Fully paid up**: today is on or after commencement date plus **Premium Paying
   Term**, and before the end of the full policy Term. Both durations must be valid
   and the premium-paying term must be shorter than the full term.
4. **Lapsed**: the saved FUP date is strictly before today minus six calendar months.
5. **Active**: none of these rules applies based on the available valid values.

Dates use **Asia/Kolkata**. Term and Premium Paying Term are positive whole years.
DD/MM/YYYY (including single-digit day/month) and YYYY-MM-DD source dates are
recognized without rewriting their stored text. February 29 anniversaries clamp
to February 28 in non-leap years; six-month cutoffs clamp to the destination
month's final day when needed.

For example, on **9 November 2026**, FUP **8 May 2026** is lapsed; **9 May 2026**
is exactly six months old and is not yet lapsed. A completed full term takes
priority over paid-up and lapse rules. A completed premium-paying term takes
priority over lapse, even when the saved FUP is old.

Blank or invalid values cannot establish a completed term or overdue date.
Other valid rules still apply. The status tooltip explains the result. This is
the agreed date-based classification; it does not verify a separate premium
receipt history. The saved Maturity date field does not override the agreed
commencement-date-plus-Term calculation.

Automatic statuses are calculated on each API read. No daily job or bulk rewrite
is required. An open page shows its last fetched result until it is refreshed.
Existing Due List and Policy Lapsation date filters continue using their saved
FUP rules; the new status does not alter those filters or the underlying FUP.

## Manually set Surrender or Death claim

1. Open a policy and click **Edit policy**.
2. Under **Status setting**, choose **Surrender** or **Death claim**.
3. Click **Save changes**. Other policy edits can be saved in the same transaction.
4. Select **Automatic (from dates)** and save to clear a manual choice.

Add Policy also offers this setting, defaulting to Automatic. Manual choices are
version checked, recorded in policy history, and preserved through ordinary
edits, PDF imports, archiving/restoring, and backups. Viewers cannot change them.

## API and deployment

Policy responses include `status`, `status_label`, `status_reason`, `status_as_of`,
and `metadata.manual_status`. Calculated status values are `active`,
`fully_paid_up`, `maturity`, and `lapsed`; manual values are `surrender` and
`death_claim`.

`POST /api/v1/policies` accepts optional `manual_status`. The existing policy PATCH
accepts `manual_status` alongside policy `values`, or without policy-field edits:

```json
{"expected_version": 3, "manual_status": "surrender"}
```

Send `manual_status: null` to resume Automatic. Omitting it keeps the saved choice.
Status-only changes use the same version and audit protection as ordinary edits.
Source policy fields remain the original 21 text values; the override lives in
policy metadata and is not changed by imports.

Apply migration **0006** using the intended database configuration before starting
the updated backend, then deploy the updated frontend:

```sh
.venv/bin/alembic upgrade head
```

This adds a nullable, constrained metadata column. Existing rows default to
Automatic. Encrypted full-database backups, scoped workspace/user backups, and
register CSV backups include manual choices. Earlier compatible scoped/register
backups remain readable; restoring an older register CSV starts with Automatic.
