# Due List

Open **Due List** in the workspace navigation to see policies whose FUP date falls
within a selected date range and whose calculated status is **Active** or
**Lapsed**. Maturity, Fully paid up, Surrender, and Death claim policies are
excluded from policy view, family view, totals, and PDF downloads, even if their
FUP falls in the selected range. It uses the saved FUP date; it does not calculate
future installments from the payment mode or change any policy values.

- Defaults to the current calendar month in **Asia/Kolkata**.
- **Last month** selects the entire previous calendar month, including December
  when opened in January.
- **Current month** returns to the current month at the time the button is used.
- **Custom dates** opens From/To fields. Both selected dates are included. Click
  **Apply range** to use the dates; editing the draft does not change the results.
- Custom ranges are limited to three calendar months in both the UI and API. For
  example, 1 January through 31 March is allowed; extending it to 1 April is rejected.
  The last allowed day is the day before the start date plus three calendar months,
  with the day clamped to the destination month's final day where necessary.

The view follows the shared **Agency / Agent code** selector. Archived policies
are excluded unless **Include archived** is checked; the business-status
restriction still applies when archived records are included.

**Payment mode** is always visible as a dropdown. **All payment modes** includes
blank modes. Other options are the distinct nonblank saved modes in the selected
workspace and agency, following the archive setting (including custom modes).
Modes match exactly: `M` and `MLY` remain separate. Selecting a mode resets
pagination and applies to both views and PDFs. The option list is independent of
the selected period and business status, so choosing a mode may give no results.

Search and commission-source filters, selectable columns, pagination, and policy details/edit
controls work as in the policy register. The default order is earliest FUP first,
with policy number as a stable tie-breaker. FUP, policy number, and policyholder
headers can change the sort order.

Choose **Policy view** (the default) for the existing policy table or **Family view**
for due policies grouped by FC Code. Both views share the applied dates, agency,
search, payment mode, commission source, archive setting, and sorting. Switching
views resets pagination while keeping those filters. Each view keeps its own
column selections. Family headers can sort by policy number, policyholder, or FUP.

Family view defaults to twelve separate columns: Policyholder, Date of birth,
Mobile, Policy number, Agent code, Commencement date, Plan, Term, Sum assured,
Payment mode, FUP date, and Total premium. Each group shows its FC Code, first
matching policyholder as a heading, distinct phone numbers and addresses, and
premium subtotal. Only policies matching the period and all filters contribute;
this view does not expand to nonmatching relatives like the general Family View.
New policies begin in separate FC families until manually assigned to a shared code. Family order follows the
first matching policy in the applied sort; policies within each family keep that
sort. Pagination selects complete families rather than splitting a family's rows.
Non-numeric or blank premiums are excluded and clearly flagged as partial or
unavailable totals. Exact decimal totals do not rewrite saved premiums.

**Download PDF (.pdf)** exports every matching policy in the selected view's
layout, using that view's visible columns. It includes records beyond the current
page. Draft dates apply only after **Apply range**. The download is disabled for
empty results or while filters are loading. Errors allow retry without saving a
partial file.

Choose **Create renewal list** to save all policies matching the applied date
range and filters across every page under a unique name. Family view saves the
matching policies individually. Reopen the saved list to track each policy's
renewal status, last contact and next follow-up. Reopen and delete saved lists
from **Renewal Lists** in the workspace navigation; list updates do not change
policy data or send reminders. See [Saved renewal lists](renewal-lists.md).

Policy PDFs use **A4 portrait**. Family PDFs use **A3 portrait** for the default
columns and automatically expand to A3 landscape or A2 landscape for wider
selections. Every selected family column stays in the same table: each policy
appears once, with no repeated records in separate column sections. Both layouts
use tight column padding and larger 9.2-point record text. The navy
**Premium Due Statement** title, India-time
generation date and filter summary appear on the first page only. Continuation
pages use compact date/column headings. Every page shows the total exported policy
count and page number; family view also shows the total family count. These counts
cover unique records.
Family layout includes family headings, contact/address footers and premium
subtotals matching the reference statement's structure. Small families
stay together; larger ones continue on subsequent pages with a repeated family
heading. Long values wrap. Only policy-layout PDFs split additional selected
columns into sections of at most eight columns, with the policy number repeated.
Source policy numbers and premiums
retain leading zeros. Packaged open-license fonts cover Latin, Hindi, Punjabi,
and Tamil, with text shaping for correct printed forms.

FUP dates are stored as original source text. The view recognizes valid
`DD/MM/YYYY` (also single-digit day/month) and `YYYY-MM-DD` dates, allowing surrounding
whitespace when interpreting a date. It retains the saved text in the response and
table. Blank, unrecognized, or impossible dates such as `31/02/2026` are excluded.
An informational count shows records with unavailable FUP dates within the
selected agency, archive setting, search, and other filters. Review those records
in the policy register if their dates need correction.

## API

Authenticated `GET /api/v1/due-list` returns a paginated policy response:

```text
/api/v1/due-list?date_from=2026-10-01&date_to=2026-10-31&limit=25&offset=0
```

Parameters:

| Parameter | Behavior |
| --- | --- |
| `date_from`, `date_to` | ISO dates; supply both, or omit both for the current Indian calendar month |
| `agent_code`, `without_agent_code` | Existing exact agency filtering; mutually exclusive |
| `search` | Name, policy number, or mobile; maximum 200 characters |
| `mode` | Exact saved payment-mode text |
| `include_archived` | Defaults to `false` |
| `commission_source` | `created`, `updated`, or `any` |
| `sort_by` | `fup_date` (default), `policy_number`, or `policy_holder` |
| `descending` | Defaults to `false` |
| `offset`, `limit` | Defaults to 0/50; maximum limit 200 |

The response includes `date_from`, `date_to`, `total`, `offset`, `limit`, `items`,
and `unavailable_fup_count`. It rejects invalid dates, reversed ranges, and ranges
over three months with HTTP 422, even if the request bypasses the frontend controls.

For the current text-based schema, the backend reads policy IDs, FUP dates,
status dates/terms, and manual status within the selected filters to interpret
dates and calculate eligibility safely. It filters statuses before counting,
sorting, paginating, or grouping, then retrieves full
policy records for the requested page. It does not cast arbitrary source strings
to PostgreSQL dates or send the complete register to the browser. A typed,
indexed derived FUP column can be introduced if register size warrants it.
Status filtering and row serialization use one India date and one read-only,
repeatable-read snapshot, including during concurrent edits.

No database migration is required. Deploy the backend and frontend together.

### Payment mode choices

Authenticated `GET /api/v1/due-list/payment-modes` returns saved mode choices as
`{"items":["M","Q","Y"]}`. It accepts `agent_code`, `without_agent_code`, and
`include_archived`. Choices stay within the authorized workspace.

### Family API and PDF download

Authenticated `GET /api/v1/due-list/families` accepts the same filter and sort
parameters. `offset` and `limit` apply to complete families (default 0/25, maximum
200). `total` is the family count; `policy_total` is the matching policy count.
Each family includes `id`, `fc_code`, `name`, `policies`, `policy_count`, `phones`,
`addresses`, `total_premium`, and `premium_unavailable_count`. All queries remain
restricted to the current user's register.

Authenticated `GET /api/v1/due-list/download` accepts the same dates and filters,
plus `view=policy|family` (default policy), and `columns`, a comma-separated ordered
list of policy fields plus optional `status`. Without columns, policy view uses
its original defaults and family view uses the twelve columns above. Policy number
is always included. Unknown/repeated columns and invalid views return HTTP 422.
Pagination never limits the export. All records are read in a single read-only,
repeatable-read snapshot; empty results return HTTP 404.

The response is `application/pdf`, named
`PolicyAtlas-Due-List-YYYY-MM-DD-to-YYYY-MM-DD.pdf`, with `Cache-Control: no-store`.
The backend generates the PDF in memory without saving a server or Drive copy.
Deploy both apps together and install the updated backend dependencies through
the normal project install (`reportlab` and `uharfbuzz`). Font files and their
license are packaged with the app. No schema migration or environment change is
required.

## Verification

```sh
.venv/bin/python scripts/run_tests.py tests/test_due_list.py tests/test_due_families.py tests/test_due_report.py -q
cd frontend
npm test -- src/test/due-list.test.tsx
```

Tests cover inclusive boundaries, invalid source dates, leap years, India-time
defaults, three-month limits, chronological pagination, agency and other filters,
authentication, custom-date drafts, and the existing policy detail view.
