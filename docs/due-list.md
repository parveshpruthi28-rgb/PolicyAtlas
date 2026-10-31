# Due List

Open **Due List** in the workspace navigation to see policies whose FUP date falls
within a selected date range. It uses the saved FUP date; it does not calculate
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
are excluded unless **Include archived** is checked. Search, payment-mode and
commission-source filters, selectable columns, pagination, and policy details/edit
controls work as in the policy register. The default order is earliest FUP first,
with policy number as a stable tie-breaker. FUP, policy number, and policyholder
headers can change the sort order.

**Download Word (.docx)** exports every policy matching the applied period,
agency, search, payment mode, commission source, archive setting, and sort order.
It uses the columns currently visible in the table, including record status, and
includes policies beyond the current page. Draft custom dates take effect only
after **Apply range**. The button is disabled for empty results or while filters
are loading. Downloads show a progress state and report errors without saving a
partial file.

The editable Word report uses landscape A4 pages, wrapped cells, repeating table
headers, page numbers, and a summary of the period, filters, and generation time
in India. Source values such as policy numbers and premiums stay as text. If more
than eight columns are selected, the report groups them into separate tables,
repeating the policy number so the same records can be identified in every table.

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

For the current text-based schema, the backend reads only policy IDs and FUP
values within the selected filters to interpret dates safely, then retrieves full
policy records for the requested page. It does not cast arbitrary source strings
to PostgreSQL dates or send the complete register to the browser. A typed,
indexed derived FUP column can be introduced if register size warrants it.

No database migration is required. Deploy the backend and frontend together.

### Word download

Authenticated `GET /api/v1/due-list/download` accepts the same date, agency,
search, payment-mode, archive, commission-source, and sorting parameters. It also
accepts `columns`, a comma-separated ordered list of policy field names plus
optional `status`. The default is the initial Due List columns and record status.
Policy number is always included. Unknown or repeated columns are rejected with
HTTP 422. Pagination does not limit the download; all matching records are read
in one read-only, repeatable-read snapshot. An empty result returns HTTP 404.

The response is a genuine `.docx` attachment named
`PolicyAtlas-Due-List-YYYY-MM-DD-to-YYYY-MM-DD.docx`, with the Word Open XML MIME
type and `Cache-Control: no-store`. The backend creates the report in memory and
does not store a copy on the server or in Google Drive. Install the updated backend
dependencies (`python-docx` and `lxml`) through the normal project install.

## Verification

```sh
.venv/bin/python scripts/run_tests.py tests/test_due_list.py tests/test_due_report.py -q
cd frontend
npm test -- src/test/due-list.test.tsx
```

Tests cover inclusive boundaries, invalid source dates, leap years, India-time
defaults, three-month limits, chronological pagination, agency and other filters,
authentication, custom-date drafts, and the existing policy detail view.
