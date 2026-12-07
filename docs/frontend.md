# PolicyAtlas frontend

The React + TypeScript application lives in `frontend/`. It uses Vite, Tailwind,
Radix dialogs, TanStack Query/Table, Lucide icons, and Supabase Auth. All policy
and PDF operations go through FastAPI, not directly to Supabase database tables.

## Run locally

Keep local PostgreSQL and FastAPI running on port 8000 as described in the main
README. In a second terminal (Node.js 22 was installed during UI setup):

```sh
cd /Users/pukkipukku/Projects/PolicyAtlas
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
cd frontend
cp .env.example .env.local
npm ci
npm run dev
```

If `.env.local` already exists, keep it rather than overwriting your settings.
Open <http://127.0.0.1:5173>. Enter the `DEV_AUTH_TOKEN` from your **backend `.env`**
in the local login form. The token stays in memory; refreshing requires entering
it again. No token is embedded in the frontend bundle. The Vite server proxies
`/backend` to FastAPI on port 8000, so local browser requests do not need CORS
configuration. Local development login is disabled in production builds.

To test the hosted API locally instead, set in `frontend/.env.local`:

```dotenv
VITE_AUTH_MODE=supabase
VITE_API_URL=https://policyatlas-api.onrender.com
VITE_SUPABASE_URL=https://YOUR_PROJECT.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_YOUR_PUBLIC_KEY
```

Add `http://127.0.0.1:5173` to the hosted backend's `CORS_ORIGINS` JSON list.
Restart Vite after changing environment settings. Use an approved **app user**
under Supabase Authentication > Users, not dashboard account credentials.
Accounts must be confirmed and approved. Initial accounts use the backend
allowlist; new signups are approved through **User approvals**.

## Included workflows

The **Active records** card counts unarchived policies whose calculated business
status is **Active**, following the selected agency. Lapsed, Fully paid up,
Maturity, Surrender and Death claim policies are excluded. The sidebar policy
count still includes all unarchived statuses; Total policies includes archived
policies too. **Due this month** replaces Archived records and counts eligible,
unarchived Active/Lapsed policies with FUP in the current calendar month in India
time, following the selected agency. Clicking the card opens the current month's
Due List, including when another period was previously selected. Counts refresh
after policy changes.

Each approved account automatically opens its own register. The existing owner's
account keeps the original register. Each user opens a single private register
directly; there are no workspace switching, creation, or member controls. Deploy migration
`0004` and configure the backend's `LEGACY_REGISTER_OWNER_ID` before deploying this
frontend; see [workspace setup](../README.md#separate-user-workspaces).

Commission bills now have a separate upload button and document-type history
filter. Policies display persistent commission creation/update flags and a source
filter. Review shows grouped installments, the selected latest DueDt, and older
FUP warnings. Commission review also shows the selected Adj.Date and effective FUP:
new policies use DueDt, and existing policies advance it by the saved payment
interval only when adjustment is present; blank/unknown modes preserve FUP.
Apply migration `0002` locally before using the new frontend; see
[commission imports](commission-imports.md) for mapping and deployment details.

- Policy search by name, number, or mobile; exact payment-mode and FUP filters;
  sorting by holder or number; server pagination and optional archived records.
- [Due List](due-list.md) offers the existing policy table and a family view of
  matching due policies, with separate name/DOB/mobile columns, subtotals, and PDF
  downloads in the selected layout. It filters by saved FUP date, defaulting to the
  current month in India. It includes a Last month shortcut, custom inclusive
  ranges of up to three calendar months, and chronological FUP sorting. Agency
  selection, search, columns, and existing policy detail/edit controls apply.
- [New Business](new-business.md) filters policies by saved commencement date,
  defaulting to the current financial year (April–March). Last FY and custom-FY controls,
  agency selection, search, and policy details are available, with no download.
- [Policy Lapsation](policy-lapsation.md) selects a complete past FUP month using
  months or years, or includes all FUP dates through that month's end. Defaults
  to six months and Exact month. The visible payment-mode picker uses saved
  modes; agency, search, archive, commission filters and policy details apply.
- A separate [Family View](family-view.md) searches all policy fields, brings
  together policies with the same F Code, and highlights matching rows. Blank
  codes appear separately. Family pagination keeps each group together, and
  existing policy detail/edit controls are available for all family policies.
- [Actions → Transfer F Code](fcode-transfers.md) provides source checkboxes,
  name/number/F Code filters, and existing or manually entered destinations.
  Selection persists across pages; a separate confirmation reviews every move.
- All 21 fields, selectable table columns, create/edit forms, version conflict
  recovery, archive/restore confirmation, and recent change history.
- Multi-PDF upload with file/batch checks, per-file processing results, duplicate
  and failure messages, extraction preview, and explicit save confirmation.
- **Discard entire import** in the review footer skips every policy in that PDF
  across all pages after confirmation. Existing policies stay unchanged; the PDF
  and extraction history remain available with a **Discarded** status. It removes
  the file from pending conflict checks. Re-upload the PDF to start a fresh review.
  **Review later** only closes the window and keeps the import pending.
- Actual import row IDs and saved versions are sent for decisions. New rows and
  unchanged rows use backend defaults. Eligible rows default to Apply, including
  updates and conflicts; change the dropdown to Skip to exclude any row.
  Archived and invalid rows default to Skip and cannot be applied in the UI.
  The final save confirmation is required before any policy changes are made.
  To include an archived policy,
  restore it in the register and refresh the preview. Unsupported or incorrectly
  extracted records can be skipped and entered manually.
- NB review preserves the seven commission-owned fields when either commission
  source flag is set. Its detail view lists the kept values and ignored NB values;
  the change comparison includes only eligible updates. Commission flags stay
  unchanged. See [import precedence](commission-imports.md#nb-statements-after-commission-imports).
- Filename/status search across the entire upload history, original PDF
  downloads, and reopening unfinished imports. File filters require deploying
  the accompanying backend change too.
- Supabase email/password login, automatic session refresh, logout, and password
  recovery and email-verified signup with administrator approval. Supabase email
  delivery/rate limits apply. See [registration and approvals](user-registration.md).

All policy fields use text inputs, including dates and monetary amounts. "Active
records" means unarchived records, not a determination of insurance coverage.
Read requests can retry once; writes/uploads never automatically retry. If an
upload times out, inspect history before trying again. Loading messages explain
Render cold starts. UI counts come from database totals; normal application data
contains no invented demo policies.

## Deploy on Render

The root `render.yaml` now defines a separate **Static Site**, `policyatlas-ui`,
alongside the existing backend. After pushing changes, sync the **existing**
Blueprint and review the new site. Do not create a duplicate backend Blueprint.
Alternatively, create the Static Site manually:

| Setting | Value |
| --- | --- |
| Repository/branch | Existing PolicyAtlas repository, `main` |
| Root directory | `frontend` |
| Build command | `npm ci && npm run build` |
| Publish directory | `dist` |
| Node.js | `22.23.3` (or supported Node 22 >= 22.12) |
| Rewrite | `/*` → `/index.html` |

Set **only these public values** on the static site:

```dotenv
VITE_AUTH_MODE=supabase
VITE_API_URL=https://policyatlas-api.onrender.com
VITE_SUPABASE_URL=https://YOUR_PROJECT.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_YOUR_PUBLIC_KEY
```

Use the publishable key from Supabase Settings > API Keys. Legacy `anon` keys
also work. Never put `DATABASE_URL`, `SUPABASE_SECRET_KEY`, `service_role`, user
passwords, or `DEV_AUTH_TOKEN` in frontend settings. `VITE_` values become public
JavaScript. The build rejects development auth and non-public Supabase keys.
Environment changes require rebuilding the frontend.

After Render assigns the UI URL, e.g. `https://policyatlas-ui.onrender.com`:

1. On **policyatlas-api > Environment**, set `CORS_ORIGINS` to a JSON array with
   that exact origin, no trailing slash: `["https://policyatlas-ui.onrender.com"]`.
   Save and deploy. The Blueprint now leaves this setting dashboard-managed
   rather than overwriting it with `[]`. Add local origins separately if needed.
   CORS does not replace backend authentication.
2. In Supabase **Authentication > URL Configuration**, set **Site URL** to the
   frontend URL and add it to **Redirect URLs**. This lets reset links return to
   the password-setting screen. Add the local origin separately for local tests.
   Use the UI URL here, not `/docs` on the backend.
3. Sign in with both approved accounts. Test search, upload, review, confirmation,
   and download. Use disposable records for edit/archive/restore testing. Local
   PostgreSQL records are not copied to production automatically.

Static hosting is free within Render's bandwidth/build allowances. The backend
keeps its existing plan and sleep behavior. Supabase limits remain unchanged.

## Checks

```sh
cd frontend
npm test
npm run build
```

The build requires the public production settings above, supplied by the host or
ignored `frontend/.env.production.local`. Flow tests use synthetic data and mocked
HTTP, never a production database. Backend integration tests use isolated PostgreSQL:

```sh
.venv/bin/python scripts/run_tests.py -q
```

References: [Vite environments](https://vite.dev/guide/env-and-mode),
[Render Static Sites](https://render.com/docs/static-sites),
[Supabase password auth](https://supabase.com/docs/guides/auth/passwords),
[Supabase redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls).

The shared **Agency / Agent code** selector defaults to **All agencies** and scopes policy counts, policy searches, Family View, and family premium totals. **Others** is always available for miscellaneous policies: select it, click **Add policy**, and the new form starts with **Agent code = Others**. New policies also inherit any other selected agency code. The Agent code field offers Others as a suggestion and still accepts custom codes. **No agent code** selects blank codes and remains separate from Others. Uploaded files remain workspace-wide. See [Family View](family-view.md#agency-selection) for exact matching and API behavior.

Use **Actions → Update addresses** for address-only Policy List uploads. The review compares current/new addresses, automatically skips ineligible records, and requires final confirmation. See [address imports](address-imports.md). Deploy with backend migration 0003.


The policy register search also matches **F Code** and the calculated **Status**
label (including partial labels such as `paid up` or `claim`). Matching is
case-insensitive; status codes such as `fully_paid_up` also work. Results combine
matches across name, number, mobile, F Code, and status before counting, sorting,
and pagination, within the selected agency and other filters. Date-based status
search uses the same India date as the returned status.

In every document upload review, the existing result counts are buttons:
**All**, **New**, **Changes**, **Unchanged**, **Skipped**, **Archived**, **Invalid**,
and **Conflict** appear when applicable. Click one to see that result category
across the entire import, including rows beyond the first API page. Changing
category returns to its first page. Click **All** to restore every row.

These filters describe the original proposed result, independently of Apply/Skip
choices. Choices are kept while switching filters and pages. Confirmation and
saving still cover decisions for the entire import, including hidden rows. The
same controls apply to NB statements, policy lists, commission bills, and saved
or discarded import history.

Policy Register, Due List, New Business, Lapsation and family results retain their
previous results during same-agency page/filter/period requests. A compact
Updating notice identifies when previous results are still on screen; tables
advertise their busy state. Agency changes do not reuse another agency's rows,
and account changes continue to use separate caches. Requests consume the query
AbortSignal so superseded work is cancelled. Uploaded files use the same notice
with their existing retained-results behavior. Date-view PDF downloads remain
disabled while results are updating.
