# New Business

Open **New Business** in the workspace navigation to see policies whose saved
commencement date falls in a selected calendar year. This is a view of the
existing register; it requires no new table or migration.

- Defaults to the current year in **Asia/Kolkata**, from 1 January to 31 December.
- **Last year** selects the complete previous calendar year.
- **Current year** returns to the current calendar year.
- Enter a **Custom year** and click **Apply year**. Draft edits do not change the
  results until applied. Whole years from 1 to 9999 are supported.
- There is no download option.

The shared agency selector, search, payment-mode and commission-source filters,
archive toggle, selectable columns, pagination, and policy detail/edit controls
apply. Archived records are excluded by default. Commencement date is visible by
default and sorts chronologically, with policy number as a stable tie-breaker.
Policy number and policyholder can also be used for sorting.

The filter uses commencement dates, regardless of when a record was uploaded or
created, and does not use FUP dates. It recognizes valid `DD/MM/YYYY` (including
single-digit days/months) and `YYYY-MM-DD`, with surrounding whitespace allowed.
Saved text remains unchanged. Blank, unrecognized, or impossible dates are
excluded, with a count shown for the selected agency and other filters.

Authenticated `GET /api/v1/new-business?year=2026&limit=25&offset=0` returns
`year`, `date_from`, `date_to`, `total`, `offset`, `limit`, `items`, and
`unavailable_commencement_count`. Omitting `year` uses the current Indian calendar
year. Invalid years return HTTP 422. Additional parameters match the register's
agency, search, mode, archive, and commission filters. `sort_by` accepts
`commencement_date` (default), `policy_number`, or `policy_holder`; `descending`
defaults to false. Pagination defaults to 0/50, with a maximum limit of 200.
There is no New Business download endpoint.

The backend shares safe date interpretation and filtering with Due List, reading
IDs and source dates within the selected filters before fetching the requested
page's complete records. Deploy the backend and frontend together.
