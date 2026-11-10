# Policy lapsation by FUP month

Open **Policy Lapsation** in the sidebar to find policies using their saved FUP
dates. Only policies whose calculated business status is **Lapsed** appear.
The selected historical FUP month narrows those results; the view does not
change stored values or archive status.

The default is **6 months → Exact month**. Presets select 6 months, 1 year or 5 years. For another period, enter a positive whole number, select
Months or Years, and click **Apply period**. Limits are 6–1200 months or 1–100
years. Editing the custom period does not apply it until submitted.

The server calculates complete calendar months relative to today in
**Asia/Kolkata**. On 4 November 2026:

| Period | Exact month | Target month and earlier |
| --- | --- | --- |
| 6 months | Lapsed policies with FUP in May 2026 | Lapsed policies with FUP on or before 31 May 2026 |
| 5 years | Lapsed policies with FUP in November 2021 | Lapsed policies with FUP on or before 30 November 2021 |

The selected day of the current month does not shorten the historical month.
Leap-year February and year transitions use actual calendar boundaries. All
supported periods are at least six months back, so their target months are wholly
in the past. The UI displays the server's computed date range or inclusive cutoff.

The existing status rule still applies **within** that month: on 4 November 2026,
only FUP dates strictly before 4 May 2026 are Lapsed. FUP on 4–31 May is excluded
from the six-month view while its status remains Active. Maturity, Fully paid up,
Surrender, and Death claim take priority over overdue FUP dates and are excluded
in both matching modes. Status filtering happens before totals and pagination,
using the same India date as the status shown on each returned row.

## Filters and policy details

- **Payment mode** is always visible. Options come from saved records in the
  selected agency/workspace and follow the Include archived checkbox. Mode text
  matches exactly: `M` and `MLY`, for example, remain separate saved values.
  Blank mode values remain included under All payment modes. The option list is
  independent of the lapse period and search, so a mode with no matching cohort
  can still be selected and produce an empty result.
- The shared **Agency / Agent code** selection, policy/name/mobile search,
  commission-source filters and Include archived checkbox apply together.
- The view defaults to chronological FUP sorting, with policy-number tie breaks.
  Policy number and policyholder sorting, pagination, selectable columns and
  policy details/editing work as in the register. Changing the period, matching
  option or filters resets pagination. A new period does not show the previous
  period's rows while loading.
- Blank or invalid FUP dates are excluded and counted within the other filters.
  Valid saved `DD/MM/YYYY` and `YYYY-MM-DD` values, including surrounding spaces
  and single-digit day/month values, are recognized without rewriting them.

Every request uses the signed-in user's existing private workspace. This view
does not provide a PDF download or create records automatically.

## API

Authenticated `GET /api/v1/policy-lapsation` accepts:

| Parameter | Default | Meaning |
| --- | --- | --- |
| `months_ago` | `6` | Whole months back, from 6 through 1200; five years is `60` |
| `include_earlier` | `false` | Include Lapsed policies with FUP through the target month's last day |
| `mode` | Unset | Exact saved payment mode |
| `agent_code`, `without_agent_code` | Unset / `false` | Same mutually exclusive agency filters as the register |
| `search` | Empty | Policy number, policyholder or mobile search |
| `include_archived` | `false` | Include archived records |
| `commission_source` | Unset | `created`, `updated` or `any` |
| `sort_by`, `descending` | `fup_date` / `false` | FUP date, policy number or policyholder ordering |
| `offset`, `limit` | `0` / `50` | Pagination; limit 1–200 |

For example, `?months_ago=60&include_earlier=true&mode=M` selects monthly-mode
Lapsed records with FUP on or before the five-year target month's end.

The response contains the normal paginated policy records plus `as_of`,
`months_ago`, `include_earlier`, `target_month_from`, `target_month_to`, `date_from`,
`date_to` and `unavailable_fup_count`. In the earlier option, `date_from` is
`0001-01-01`; the target-month fields still identify the selected historical month.
The server date is authoritative and cannot be overridden by a client parameter.

Authenticated `GET /api/v1/policy-lapsation/payment-modes` returns
`{"items":["M","Q","Y"]}` with the modes actually present. It accepts the agency
and archive filters and cannot expose another workspace's modes.

Deploy **both backend and frontend** for this feature. No migration or new
environment variable is required.

## Developer checks

```sh
.venv/bin/python scripts/run_tests.py -q tests/test_lapsation.py tests/test_due_list.py tests/test_new_business.py tests/test_workspaces.py
cd frontend
npm test
npm run build
```
