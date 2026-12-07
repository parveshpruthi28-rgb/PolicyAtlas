# Monthly commission bill imports

Use **Upload Commission Bill** for the LIC portrait report containing
**Agency Commission - Details (annexure-A)**. Use **Upload NB Statement** for the
existing landscape report. Selecting the wrong document type produces a failed
history entry without saving policy records. Summary/payment/recovery sections
are not policy rows. Scanned PDFs and unrecognized layouts require a separate parser/OCR.

## Mapping

| Detail column | Policy column |
| --- | --- |
| PolicyNo | policy_number, retained as text and matched exactly |
| PH Name | policy_holder |
| Pln in Pln/Tm | plan, preserving leading zeros |
| Tm in Pln/Tm | ppt (Premium Paying Term), preserving leading zeros |
| DueDt | fup_date, using the adjustment/payment-mode rule below |
| Risk Date | commencement_date |
| Premium | base_premium and total_premium |
| Agent Code in the bill header | agent_code, with an optional LIC prefix/suffix removed |

Tm updates Premium Paying Term, not policy Term. Existing Term values are preserved; newly created policies have an empty Term. Other business columns are not written to policies. Existing unmapped fields,
including source_page, remain intact; they are empty for newly created policies.
Source serial/page and Adj.Date are tracked in import provenance instead of adding
policy columns. Extracted source values remain unchanged; preview and commit
resolve the effective FUP date using the same rule.

## Header agent code

Commission imports read the labelled **Agent Code** (or **Agency Code**) field
in the top of the bill, including summary-only pages. The normalized code is
used for every policy extracted from that PDF. `LIC0084213R`, `LIC 0084213R`,
`0084213RLIC`, `0084213R LIC`, and `0084213R` all save as `0084213R`.
Only the optional LIC marker is removed; leading zeros and the code's letter
case are retained. Branch Code, Leader Code, the filename, and adjacent address
text are not used as agent codes. Unrecognized labelled codes fail extraction;
conflicting codes across pages fail the PDF rather than mixing agencies.

The code is included in the preview and change history. New policies receive
it when the import is committed; matching policies update it through the usual
Apply/version checks. Uploading alone does not change policies. Missing headers
produce a warning, keep an existing agent code, and leave new policies blank.
The agency dropdown refreshes after a successful import. As before, agent code
is not among the seven commission-protected fields: a later NB import may
update it under the existing NB rules.

## FUP date rule

- **New policy without a saved payment mode:** leave FUP blank, whether or not
  Adj.Date is present. DueDt stays in the source details for reference. Add the
  missing mode/FUP through FPR or manual editing; later commission updates use
  the saved mode and the adjustment rule below.
- **Existing policy, blank Adj.Date:** retain the saved FUP date. Other mapped
  commission fields can still update.
- **Existing policy, saved FUP equal to or later than DueDt plus the payment interval:**
  retain the saved FUP. Calculate the target date first, then compare actual
  month/year against that target, ignoring the day.
  Other mapped commission fields can still update.
- **Existing policy, saved FUP earlier than DueDt plus the payment interval or blank, Adj.Date present:**
  add the interval below to DueDt, using the policy's saved payment mode.
  Set the target month/year while preserving the saved FUP day. If saved FUP is
  blank, use the DueDt day. Clamp the day to the last valid day of the target month.
  Adj.Date is a gate, not the calculation base.
- **Existing policy, nonblank invalid saved FUP:** retain FUP and show a warning
  to correct it manually, as with FPR updates.
- **Existing policy, missing/unsupported mode:** retain FUP and show a warning.
  Single-premium and unrecognized modes have no inferred interval.

| Saved payment mode | Months added to DueDt |
| --- | --- |
| M / MLY | 1 |
| Q / QLY | 3 |
| H / HLY | 6 |
| Y / YLY | 12 |

Mode comparison ignores case and surrounding whitespace without modifying the
stored mode. Calendar arithmetic clamps to the last valid day of the target
month: 31/01/2026 plus one month becomes 28/02/2026. Calculated FUP values use
DD/MM/YYYY. The calculation starts from source DueDt on every attempt; retries
never add an interval to the previously saved FUP.

For repeated policy numbers, the previously selected latest DueDt row supplies
Adj.Date too. A blank Adj.Date on that row does not fall back to an earlier
installment's adjustment date. Missing dates and `-`/`—` are treated as blank;
impossible calendar dates such as `31/09/2025` are accepted as printed, with a
warning identifying the field, page, and source row. They do not reject the bill.
Invalid DueDt or Adj.Date on the selected row leaves an existing FUP unchanged;
new policies still keep FUP blank. Risk Date is retained as printed, including
an invalid value, and does not prevent other mapped fields from being imported.
Dates are never silently corrected.

Preview `values.fup_date` and its change comparison show the value to save.
`source_details.source_rows[].values.fup_date` retains raw DueDt, while
`selected_adjustment_date`, per-source `adjustment_date`, and `fup_calculation`
explain the calculation. The UI shows source DueDt, Adj.Date, saved payment mode,
and effective FUP. The backend recalculates under policy locks when committing;
stale update versions require refreshing the preview.

Commission API overrides cannot replace FUP directly or bypass this rule. Use the
ordinary policy edit API for a separate manual FUP correction.

## Repeated policy numbers

All raw detail rows are validated against the page premium totals, grand premium
total, and consecutive S.No sequence before grouping. No summary commission total
is used as a premium total. Source rows count toward MAX_POLICY_ROWS even when
many installments belong to one policy.

Repeated policy numbers become one staged policy row. The latest chronological
DueDt wins; its premium is used, not the sum of installments. Source serial is a
stable tie-breaker when dates are identical. Dates are ordered by the printed
year, month, and day, including impossible dates: `31/09/2025` sorts after
`30/09/2025` and before `01/10/2025`. Warnings from all source rows remain visible,
including installments that are not selected. Names, plans, terms, commencement
dates, or premiums that differ inside a group trigger a conflict requiring an
explicit apply/skip decision. The review dialog shows every mapped source row,
page/serial, and the selected row, so the choice can be inspected. An apply
decision accepts the displayed selected candidate; skip leaves the policy alone.

An apply decision cannot bypass the saved-FUP comparison. Archived policies must be restored
separately or skipped. Current record versions are checked during commit, so an
edit made after preview requires refreshing and reviewing again.

## API

1. `POST /api/v1/commission-imports`, multipart `files` (multiple PDFs allowed).
2. `GET /api/v1/imports/{id}` for preview, using its real row IDs and versions.
3. `POST /api/v1/imports/{id}/commit`, using the same decision format as NB imports.

To skip the whole bill, use **Discard entire import** in the review window, or
`POST /api/v1/imports/{id}/discard` (no request body). This also works for NB
statements. The response contains the import ID, `status: discarded`, the number
of `skipped` policy rows, and `discarded_at`. Discarding is idempotent, retains the
PDF and all extracted rows, and never changes saved policies. Discarded drafts
stop participating in pending-import conflicts and cannot be committed. Saved
imports cannot be discarded (409); re-upload a discarded PDF for a new preview.
Uploaded-file history supports `status=discarded` and includes `import_status`
for duplicate upload entries pointing to the same review. Discard metadata is
stored in the existing import summary, so no schema migration is required.

Authentication and upload limits are shared with NB imports. Upload attempts and
imports include `document_type` (`nb_statement` or `commission_bill`). Identical
file detection is scoped by document type, so uploading through the wrong button
does not stop a later correct upload. The original PDF is stored privately.
Import `total_rows` is the number of grouped policies; `source_totals.source_rows`
is the number of original detail rows. Preview `source_details` contains the
selected source serial/page, conflicting field names, and mapped source values.

Commission imports can only override mapped fields. Existing policies merge only
the mapped nonempty values; the backend rejects overrides of other fields.
Actual create/update changes are audited as `commission_create` and
`commission_update`, with the source import ID, filename and document type exposed
through policy history.

## Source flags

### NB statements after commission imports

If either commission source flag is `yes`, later NB imports preserve these saved
fields: policyholder name, plan, PPT, FUP date, commencement date, base premium,
and total premium. This applies even when a protected value is empty. NB can
populate or update the remaining fields, including F Code, payment mode, DOB,
policy Term, nominee, address, email, and mobile. Empty NB values still preserve
existing values unless an eligible field is explicitly cleared through the API.
Both commission flags remain unchanged. NB does not rewrite Adj.Date provenance.

Preview and commit apply the same precedence rule. The preview returns effective
`values`, eligible `changes`, and `preserved_commission_fields`, whose entries
show the saved `current` value and ignored NB `incoming` value. The review UI
explains which fields are retained. Extracted NB rows remain unchanged for history.
NB overrides cannot bypass protection. If only protected values differ, the row
is unchanged and does not increment the policy version or add change history.

Commission imports can still update their mapped fields using the FUP rule above.
Pending-import conflicts compare only fields both imports can actually write.
Policies without either commission flag retain normal NB import behavior. This
rule needs no database migration and does not alter already-saved records until
an import is confirmed. Normal timestamps, audit history, and last-import metadata
still record NB updates to eligible fields.

The original policies table still has 21 TEXT fields. These persistent TEXT flags
live in policy metadata and are read-only through the policy API:

- `created_from_commission_bill`: `yes` when a commission import first creates
  the policy; otherwise `no`.
- `updated_from_commission_bill`: `yes` after a commission import changes existing
  policy values; otherwise `no`. Identical values do not mark an update.

Both flags can be `yes`. Later manual edits and NB imports do not clear them.
The register and policy detail dialog show these flags. Policy list filtering:
`commission_source=created|updated|any`. Uploaded-file filtering:
`document_type=nb_statement|commission_bill` (combinable with filename/status).

## Migration and deployment

Migration `0002` adds document types, grouped-row provenance and source flags.
Existing uploads/imports are marked NB statements and existing policy flags are
backfilled to `no`. Existing policy values and PDFs are preserved.

For a local backend, from the repository root, apply the migration before using
the updated app:

```sh
.venv/bin/alembic upgrade head
```

Render's existing `python -m app.deployment serve` start command applies migrations
under its database migration lock. Deploy the backend before using the new UI;
an older backend does not have the commission endpoint or source metadata.
No new secrets or Python/Node packages are needed. Do not commit the sample PDFs.

The FUP rule uses parser version `agency-commission-v3` and needs no additional
database migration. Older imports did not retain Adj.Date: their existing-policy
FUP is preserved with a warning rather than guessing whether adjustment occurred.
Re-uploading an older-parser commission PDF creates a fresh current-parser preview
and reuses its stored original, even when the policies already exist. Completed
import receipts remain unchanged. Repeated uploads reuse the current-parser preview.

To run checks with both supplied samples in an isolated temporary database:

```sh
.venv/bin/python scripts/run_tests.py \
  --sample-pdf /Users/pukkipukku/Downloads/nb.pdf \
  --commission-pdf /Users/pukkipukku/Downloads/CM-13R-20260802-0084213R.pdf -q
```

The supplied commission sample validates as 93 detail rows, 87 grouped policies,
three repeated-policy groups, and a raw premium total of 484920.00. Tests also
exercise importing the NB sample first and then applying the commission bill,
checking exact matching and preservation of unmapped policy fields.

Parser version `agency-commission-v4` adds header agent-code extraction; version
`agency-commission-v3` introduced the Tm-to-`ppt` mapping. Pending imports from older
versions also use this mapping when reviewed or saved; their extracted source
rows remain unchanged. Re-upload a PDF to get fresh source metadata. Already
saved policies are not changed automatically.

Older pending imports without header provenance preserve saved agent codes and show a re-upload warning. Re-upload the same PDF to create a fresh v4 preview that reads its header, reusing the stored PDF. Already committed policies are updated only after you review and apply that preview. No database migration is required.

Commission extraction releases each page’s layout/text caches after processing, including summary-only pages and failures. Temporary header crops used to read Agent Code are also closed immediately. Extracted rows, totals, and provenance are retained. No mapping, parser version, migration, dependency, or environment change is required for this memory optimization.

Parser version `agency-commission-v5` accepts impossible calendar dates with
review warnings while preserving the printed values. Re-upload a previously
rejected bill after deploying the updated backend. No database migration or new
dependencies are required; premium totals and row-sequence checks still apply.

Parser version `agency-commission-v6` also accepts a grand total that overflows
onto a separate final page containing only that total and the report footer.
Detail pages still require their heading, columns, page totals and consecutive
source rows; the grand premium total must match all extracted rows. Duplicate
totals and unexpected content on the total page are rejected. Re-upload a
previously rejected bill after deploying the backend; no migration is required.
