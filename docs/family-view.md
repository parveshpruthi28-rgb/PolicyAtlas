# Family View

Open **Family View** in the workspace navigation. Search any policy value, such
as a name, policy number, F Code, mobile, email, address, plan, or FUP date. The
backend finds matching policy rows, then returns every visible policy with those
rows' F Codes. Matching rows are highlighted and list the fields that matched;
other policies are labelled **Family policy**. An empty search browses all groups.

- Membership uses the exact stored, nonblank F Code. Codes are case-sensitive
  and are not trimmed or rewritten. `F001`, `f001`, and `F001 ` are distinct.
- Empty or whitespace-only F Codes never join unrelated policies. Each such
  policy appears in its own **No F Code** card.
- Inside a family, policies are grouped for display by the exact policyholder
  name and date of birth. Unnamed policies remain separate. These headings do
  not establish identity or infer relationships such as parent or spouse.
- Search is case-insensitive literal substring matching across all 21 source
  fields, including dates and amounts as text. `%` and `_` are literal characters.
  For mobile searches containing digits, spaces, brackets, and hyphens are also
  ignored during comparison. Stored values remain unchanged.
- Archived rows neither trigger matches nor appear among relatives unless
  **Include archived** is checked. That switch applies to the whole lookup.
- Pagination counts family cards, not individual policies. All visible policies
  in a selected family are returned together; relatives are never truncated by
  the family page size.
- Each card shows the sum of `total_premium` for all visible policies in that
  group, including relatives that do not match the search. Archived policies
  contribute only when **Include archived** is checked. Amounts are summed as
  recorded, without annualizing payment modes or changing stored text. Plain
  numeric amounts and Western/Indian comma grouping are accepted. Missing or
  unreadable amounts are excluded and a **Partial total** notice gives their
  count; if none can be read, the total displays **—**. Blank F Code cards show
  only their individual policy premium.
- Open any policy to use the existing detail, edit, history, archive, and restore
  controls. Saved edits refresh the family results, including F Code changes.

## Agency selection

The **Agency / Agent code** selector above the workspace overview defaults to
**All agencies**. Options come from distinct stored codes, including archived
policies. **No agent code** groups empty and whitespace-only agent codes.
Nonblank codes are matched exactly, preserving leading zeros, case, and spaces.

Selecting an agency scopes policy counts, the policy list, family search,
family expansion, and family premium totals. A relative under another agency
is excluded even if its F Code matches. Search and other filters still apply
within that agency; changing agency resets pagination and retains search filters.
The selection stays while switching workspace pages and resets to All agencies
on a fresh app load. Uploaded files and upload/import/transfer actions remain
workspace-wide. Selecting an agency does not change any stored policy values or
automatically assign the code to new or imported policies.

## API

`GET /api/v1/families` requires the same bearer authentication as policy APIs.

| Query parameter | Default | Meaning |
| --- | --- | --- |
| `search` | empty | Search text, at most 200 characters; surrounding whitespace ignored |
| `agent_code` | omitted | Exact stored code; cannot combine with `without_agent_code=true` |
| `without_agent_code` | `false` | Only policies with empty/whitespace agent codes |
| `include_archived` | `false` | Include archived policies when finding and expanding families |
| `offset` | `0` | Number of matching groups to skip |
| `limit` | `10` | Groups per page, between 1 and 50 |

The response contains `total`, `offset`, `limit`, and `items`. Each group has:

- `id`: stable family identifier, prefixed `family:` for an F Code or `policy:`
  for an individual record without a code.
- `f_code`: exact source text, or `null` for a policy without a usable code.
- `policy_count`: all visible policies in the group.
- `matching_policy_count`: policies matching a nonempty search, or zero when browsing.
- `total_premium`: exact decimal sum as a string, with at least two decimal
  places, without rounding source fractions.
- `premium_unavailable_count`: number of blank or nonnumeric premium values
  excluded from the sum; all unavailable returns `"0.00"` with this count equal
  to `policy_count` (the UI displays **—**).
- `policies`: existing policy `values` and `metadata`, plus `matches_search` and
  `matched_fields` (source field keys). Details remain available in the policy API.

`GET /api/v1/policies` accepts the same `agent_code` and `without_agent_code`
parameters, combined with its existing filters. Both APIs reject codes longer
than 10,000 characters or mutually exclusive agency parameters with 422.

`GET /api/v1/agent-codes` requires bearer authentication and returns
`{"items": ["0007", "B02"], "has_unassigned": true}`. Options are distinct,
sorted, nonblank codes from all saved policies (including archived rows),
independent of the current search, page, or selected agency. Deleted policies
no longer contribute options.

The frontend also always offers **Others**, even before any policies use it.
It filters by the exact saved value `agent_code=Others`; blank agent codes remain
under **No agent code**. To manually add a miscellaneous policy, select Others
in the agency selector, then click **Add policy**. The form prefills that code,
which stays editable. The API's agent-code list continues to report saved codes.

Example: `/api/v1/families?search=Green%20Lane&limit=10` finds policy rows whose
fields contain `Green Lane`, then includes their families' other policies too.

## Deployment and verification

Deploy the backend and frontend together. No schema migration, new table,
dependency, or environment setting is needed. The existing policy list retains
its current search behavior.

Backend tests cover every searchable field, expansion to nonmatching relatives,
multiple families, exact codes, blank-code isolation, phone formatting, archived
rows, literal wildcards, pagination, authentication, and regrouping after edits.
UI tests cover navigation, matching highlights, relative edits, query parameters,
pagination, blank-code cards, empty results, and retrying a failed lookup.

Family heads can be selected through **Actions → Choose Family Head**. See [family-heads.md](family-heads.md) for roles, ordering, and deployment.
