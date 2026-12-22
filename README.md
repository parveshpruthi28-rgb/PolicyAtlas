# PolicyAtlas

The React + TypeScript UI is in [`frontend/`](frontend/). It includes policy search,
filters, editing, archive/restore, PDF import review, and uploaded-file history.
The Due List can save named [renewal lists](docs/renewal-lists.md) for later review.
See [frontend setup and Render deployment](docs/frontend.md) to run the UI or host it.
Monthly commission bills have a separate upload flow; see
[commission mapping, review rules, and migration](docs/commission-imports.md).

## Backend

FastAPI backend for approved users to upload policy reports, review extracted records,
and manage separate policy registers in PostgreSQL. Each policy stores the 21 source
CSV fields as PostgreSQL `TEXT`, with workspace ownership. Policy numbers are unique
within each workspace.

## Run locally

Requires Python 3.12+ and PostgreSQL 16+. On macOS, install PostgreSQL 17
using Homebrew and start its local service:

```sh
brew install postgresql@17
brew services start postgresql@17
export PATH="$(brew --prefix postgresql@17)/bin:$PATH"
pg_isready -h localhost -p 5432
```

Wait until `pg_isready` reports `accepting connections` before continuing.
The PATH command applies to the current terminal. Run it again in a new terminal
when you need `psql`, `createdb`, or `pg_isready`.

Create the application role and database once, using your macOS account's
Homebrew PostgreSQL administrator connection:

```sh
psql -d postgres -v ON_ERROR_STOP=1 -c "CREATE ROLE policyatlas WITH LOGIN PASSWORD 'policyatlas';"
createdb --owner=policyatlas policyatlas
psql -h localhost -U policyatlas -d policyatlas -W -c "SELECT current_database(), current_user;"
```

Enter `policyatlas` when prompted for the local database password. If the role
and database already exist, skip their creation commands. These credentials
match `.env.example` and are intended for local development.

Official installation reference: <https://formulae.brew.sh/formula/postgresql@17>.

Run the following commands from the project root. If `.venv` is already prepared,
skip its creation and dependency installation. Create `.env` only if it does not
already exist; keep any existing configuration.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -c constraints.txt -e '.[dev]'
cp .env.example .env
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port 8000
```

The local database connection is:

```dotenv
DATABASE_URL=postgresql+psycopg://policyatlas:policyatlas@localhost:5432/policyatlas
```

If using another PostgreSQL installation, set its connection in `.env`.
The database is selected explicitly by configuration, not by detecting the
machine's hostname. Check <http://127.0.0.1:8000/ready> after starting the API;
it should return `{"status":"ready"}`.

Open <http://127.0.0.1:8000/docs>. Click **Authorize** and enter the local token
`local-development-token` (or your configured `DEV_AUTH_TOKEN`). Protected requests
use `Authorization: Bearer TOKEN`. `/health` and `/ready` do not require login.
The local token is for development on your computer; production requires Supabase
authentication and an allowlist of approved accounts.

PostgreSQL stores its data in the local service's data directory, independently
of `.venv`. No tables are created at API startup: run Alembic migrations first.
Stop the API with Ctrl+C, and stop PostgreSQL with
`brew services stop postgresql@17`. Stopping the service preserves its data.

## Separate user workspaces

Each approved Supabase account receives its own empty workspace automatically on
its first authenticated API request. Repeated logins open the same register. Policies,
uploads, imports, history, reports, and maintenance actions are restricted to that
user's register. The same policy number or PDF can exist independently in different
workspaces. Local development has one identity and continues using its local register.

The existing register belongs to the account configured in `LEGACY_REGISTER_OWNER_ID`.
Set this to the existing owner's Supabase Auth UUID before deploying, and keep it
fixed when adding accounts to `ALLOWED_USER_IDS`. If only one account is approved,
it can be inferred; multiple accounts require an explicit owner. Migration `0004`
preserves all existing records in the **Existing register** workspace and grants
initial access only to that owner. Other accounts receive no access automatically.

Each account opens exactly one register directly. Workspace switching, additional
workspace creation, and member management are unavailable in both the app and its
API. The database structure is retained for future sharing support. Extra workspaces
and memberships created before this simplification remain stored, with their data
intact, but cannot be selected or used to access another register through the app.
Existing users keep their original personal register; this change requires no new
schema migration and does not merge or delete records.

Run `.venv/bin/alembic upgrade head` with the intended database configuration and
deploy both backend and frontend together. On Render, set `LEGACY_REGISTER_OWNER_ID`
in the backend environment; changing the local `.env.production` does not update
Render's environment. Migrations are also run by `app.deployment serve` on deployment.

API clients can retrieve their single register with `GET /api/v1/workspaces`; the
existing response shape is retained as an `items` array containing one entry.
Every data request automatically uses that register. An optional `X-Workspace-ID`
header is accepted only when it matches the user's own register; any other UUID
returns HTTP 403, even if an older membership exists. Access is checked by the
backend on every request, including file downloads.
New accounts must still be created/confirmed in Supabase and added to the allowlist.

## Import PDFs

1. Call `POST /api/v1/imports` with one or more multipart fields named `files`.
2. Each response entry has an upload ID, filename, status, and (if extracted) an
   import ID. Statuses are `processed`, `duplicate`, or `failed`. Files in a batch
   are processed independently; inspect each entry even when HTTP status is 200.
3. Fetch `GET /api/v1/imports/IMPORT_ID` for a preview. Use `offset` and `limit`
   for all rows; the default is the first 100. Counts cover the entire file.
4. Call `POST /api/v1/imports/IMPORT_ID/commit` with `{}` to insert new records
   and leave identical existing records unchanged. An existing policy's changed
   fields require an explicit decision and its current edit version.

In Swagger, the **Save new policies** request example is `{"decisions": []}`,
which has the same effect as `{}`. Use the `import_id` from the upload response
as the path parameter. Do not submit placeholder row IDs such as `"string"`;
row decisions must use real `rows[].row_id` values from that same import's preview.

```sh
curl -H 'Authorization: Bearer local-development-token' \
  -F 'files=@/path/to/first.pdf' \
  -F 'files=@/path/to/second.pdf' \
  http://127.0.0.1:8000/api/v1/imports

curl -H 'Authorization: Bearer local-development-token' \
  http://127.0.0.1:8000/api/v1/imports/IMPORT_ID

curl -X POST -H 'Authorization: Bearer local-development-token' \
  -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:8000/api/v1/imports/IMPORT_ID/commit
```

An update/skip decision body looks like:

```json
{
  "decisions": [
    {"row_id": "ROW_TO_UPDATE", "action": "apply", "expected_version": 2},
    {"row_id": "ROW_TO_SKIP", "action": "skip"}
  ]
}
```

Optional `overrides` on an apply decision make explicit corrections, e.g.
`"overrides": {"email": ""}` clears an existing email. A blank incoming source
field otherwise preserves the current saved value. A missing policy number can
be supplied through an override while in staging; a nonempty source policy number
and every saved policy number remain immutable. Original extracted rows and the
original PDF remain available for comparison; corrections are recorded in the
commit decisions and policy change history.

Conflicting rows across pending files require an explicit apply/skip choice.
Repeated policy numbers within one PDF require skipping all but one row. A
policy created or edited after preview is checked again at commit. Conflicts
return HTTP 409; refresh the preview and submit the current version. Archives
must be restored explicitly before an import can update them.

Each file's policy changes commit atomically. Retrying a successful commit
returns its saved result without applying changes again. Previously skipped rows
are not applied by retrying a committed import.

### Supported PDF format

The initial parser supports digital, landscape **N. B. Statement** reports matching
the supplied sample. It uses `pdfplumber` word positions, joins contact lines across
page boundaries, checks the header layout, and reconciles policy count and amount
totals against the report footer. NB, commission, and address Policy List parsers
release page layout/text caches after each page (including failures), retaining
only extracted text and provenance. Live-server overhead and concurrent uploads
still contribute to memory use. It does not guess a parser for other layouts.
Unknown layouts, scans without a text layer, corrupt PDFs, and password-protected
PDFs produce file-specific errors. Additional report types can get separate parsers
and map their records into new tables keyed by `policy_number`.

NB parser `nb-statement-v2` excludes positioned NEFT `ISSUED ON -`/date notes
from contact continuations, including wrapped email/mobile lines. It preserves
the NEFT flag and genuine contact text. Re-upload PDFs parsed by an older version
to obtain a fresh review with corrected contacts; policies change only on commit.
Failed uploads can also be retried normally. No schema migration is required.

Dates, amounts, phone numbers, and codes are stored as extracted strings. There
is no date conversion, monetary rounding, or leading-zero removal. Layout whitespace
and line wrapping are normalized during extraction, and the contact labels
`email-` and `Mobile-` are separated into their own columns. The original PDF is
retained as the authoritative source. Missing optional fields stay empty strings;
warnings do not invent replacement values. Invalid keys must be corrected or skipped.

Totals validation uses temporary decimal arithmetic without changing stored values.
SQL text sorting is lexicographic; any future date/amount reports must explicitly
parse values without rewriting the source fields.

Defaults: 10 files per request, 10 MiB per file, 30 MiB total PDF content,
100 pages and 5,000 rows per PDF. Multipart overhead has a separate 1 MiB allowance.
`MAX_*` environment variables configure these limits. A rejected oversized request
has no per-file history because the request was not accepted. Oversized individual
files in an otherwise accepted batch get a failed history entry and no misleading
partial-content hash. Upload parsing is synchronous and bounded. A process
interruption during extraction may leave a `pending` history entry; upload the
file again to retry. After review, final confirmation starts a persistent
background save with row progress, percentage, elapsed time and an approximate
time remaining in a separate popup. Its Close button dismisses the popup while
saving continues in the background; return through Uploaded files to check progress.
Saving cannot be cancelled. See [background import saving](docs/import-progress.md).

## Address updates from Policy Lists

Use **Actions → Update addresses** to update only addresses of matching existing
policies from BLISS Policy List PDFs. No policies are created. Review the current
and new address before saving. See [address-import behavior and deployment](docs/address-imports.md).

## Policy API

The [Policy Lapsation view](docs/policy-lapsation.md) finds policies by a past FUP
month or that month and earlier, with payment-mode and agency filters. Calendar
month cutoffs are calculated in India time; saved FUP text is preserved.

All policy fields in request bodies must be JSON strings, including amounts.
Numbers, booleans and null are rejected instead of coerced.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/v1/policy-lapsation` | Policies in a historical FUP month or through that month's end |
| GET | `/api/v1/policy-lapsation/payment-modes` | Saved payment modes within the selected agency/workspace |
| POST | `/api/v1/backups/export` | Administrator-only encrypted application-record backup by workspace or owner |
| POST | `/api/v1/address-imports` | Stage address-only updates from Policy List PDFs; no new policies |
| GET | `/api/v1/policies` | Search, exact agency/mode/FUP-date filtering, pagination, text sorting |
| GET | `/api/v1/agent-codes` | Distinct agency codes and whether unassigned policies exist |
| GET | `/api/v1/families` | Search all policy fields and show all policies sharing each matching F Code |
| GET | `/api/v1/fcode-transfers/candidates` | Filter active policies for transfer source/destination selection |
| POST | `/api/v1/fcode-transfers` | Atomically assign selected policies to an existing or new F Code |
| GET | `/api/v1/policy-deposits/candidates` | Search active policies by policy number |
| GET | `/api/v1/policy-deposits/{policy_number}/preview` | Review selected installments and the proposed next FUP |
| POST | `/api/v1/policy-deposits/{policy_number}` | Mark the reviewed installment as paid and advance FUP once |
| DELETE | `/api/v1/maintenance/files` | Permanently remove tracked PDFs, upload history, and imports; keeps policies |
| DELETE | `/api/v1/maintenance/policies` | Permanently clear all policy rows and dependent metadata/history; backend only |
| POST | `/api/v1/policies` | Create a policy; `policy_number` is required |
| GET | `/api/v1/policies/{policy_number}` | Read values and metadata |
| PATCH | `/api/v1/policies/{policy_number}` | Edit supplied fields with `expected_version` |
| DELETE | `/api/v1/policies/{policy_number}?expected_version=VERSION` | Archive a policy |
| POST | `/api/v1/policies/{policy_number}/restore` | Restore an archive with `expected_version` |
| GET | `/api/v1/policies/{policy_number}/history` | Paginated change history |
| GET | `/api/v1/imports` | Paginated extraction/import history |
| POST | `/api/v1/imports/{id}/discard` | Skip an entire pending PDF import, retaining its file/history and clearing pending conflicts |
| POST | `/api/v1/commission-imports` | Upload commission bills; review/commit through shared import endpoints |
| GET | `/api/v1/uploaded-files` | Upload history, including duplicates and failures |
| GET | `/api/v1/uploaded-files/{id}/download` | Authenticated download of a stored original |

Example edit:

```json
{
  "expected_version": 1,
  "values": {"mobile": "+910000000000", "base_premium": "00100.00"}
}
```

`GET /policies` accepts `search`, `mode`, `fup_date`, `agent_code`,
`without_agent_code`, `offset`, `limit`,
`sort_by=policy_number|policy_holder`, `descending`, and `include_archived`.
`commission_source=created|updated|any` filters by persistent commission source
flags in metadata. Upload history also accepts `document_type=nb_statement|commission_bill`.
Single-policy reads also accept `include_archived=true`. Policy responses nest
the original fields under `values` and typed system information under `metadata`.
Policy edit/archive versions and import confirmation decisions are checked inside
PostgreSQL transactions. Advisory locks serialize overlapping edits and inserts.

The separate [Family View](docs/family-view.md) searches all 21 source fields,
expands results by exact F Code, and highlights the policies that matched.
Archived policies are excluded by default, and blank F Codes remain separate.
The shared agency selector defaults to All agencies and scopes policy counts,
policy search, families, and their premium totals. See [agency filtering](docs/family-view.md#agency-selection).

Use [Actions → Transfer F Code](docs/fcode-transfers.md) to select policies with
checkboxes and move them to an existing or manually entered family code.

Use **Actions → Policy deposit** to search a policy number, review its details,
and use the left/right arrows to choose how many installments were paid. The
default is one installment; the left arrow undoes an extra advance. Each installment
advances FUP by the payment mode: monthly 1 month, quarterly 3 months, half-yearly
6 months, or yearly 12 months. For six monthly payments, select **6 installments**,
review the final FUP, then select **Mark as paid** once. Arrows only preview the
change; nothing is saved until that final click.
The date is calculated from the current FUP, including overdue dates, and clamped
to the last valid day at each installment when its destination month is shorter. Blank/invalid dates,
unsupported modes, single-premium policies, and archived policies cannot be paid.
Correct the policy details first when needed.

The deposit updates `policies.fup_date`, increments `policy_metadata.version`,
and records the actor and full before/after values in `policy_changes` with action
`policy_deposit`, in one transaction. Other policy fields and commission flags
are preserved. It uses the existing workspace isolation and needs no migration.
It records the FUP change in history; it does not create a cash/payment ledger.
The preview accepts an `installments` query parameter (default 1) and supplies a
stable `review_id` for that policy version. POST sends the selected `installments`
with `expected_version`, `expected_fup_date`, `expected_mode`, and
`expected_next_fup_date`. Older clients that omit `installments` still pay one.
Repeating the same reviewed request returns the original
result without another installment. Changed policies require a fresh review.
After an uncertain network result, retry **Mark as paid** with the same review.

## Clear all uploaded files (backend maintenance)

Use `DELETE /api/v1/maintenance/files` with normal bearer authentication and
`{"confirmation":"DELETE_ALL_FILES","expected_file_count":12}`, replacing `12`
with the unfiltered total from `GET /api/v1/uploaded-files?limit=1`.
This permanently removes tracked stored PDFs, upload history, and import rows
across all agencies. Saved policies and audit snapshots stay; their import
links are cleared. There is no UI button. See [cleanup instructions and retry
behavior](docs/delete-all-files.md) before using it. No database migration is needed.

## Clear all policies (backend maintenance)


`DELETE /api/v1/maintenance/policies` permanently deletes **all** policy records,
including archived records, and their `policy_metadata` and `policy_changes` rows.
The current workspace's FC counter resets in the same transaction, so new or
reuploaded policies start again at `FC001`. Other workspaces keep their counters.
It requires the same approved-user bearer authentication as other private APIs.
There is no frontend control or frontend call for this operation; it remains
available in the backend API documentation. It does not introduce a separate
administrator role.

First inspect `GET /api/v1/policies?include_archived=true&limit=1` and use its
`total` as `expected_policy_count`. The DELETE request body is:

```json
{
  "confirmation": "DELETE_ALL_POLICIES",
  "expected_policy_count": 156
}
```

Replace `156` with the actual count, including archived rows. A count mismatch
returns 409 without deleting anything. The response reports `deleted_policies`,
`deleted_metadata`, and `deleted_changes`. Deletion is transactional and waits
for in-flight backend policy writes. Future tables with policy foreign keys will
block deletion rather than being silently erased by a cascading delete.

Uploaded PDFs, upload history, imports, and their extracted source rows are
retained. This clears the policy register, not all copies of policy information
in source files or import history. Previously committed imports remain committed;
their commit endpoint does not replay them. To restore deleted policies, upload
the same PDF again: if any source policy numbers are missing, a fresh preview is
created (`status: processed`, with `duplicate_of_id` linking the earlier upload).
Review and confirm the new import to save it. Stored PDFs and previous receipts
are preserved. Retries reuse a pending preview; when all source policies still
exist, the upload links to its existing import as a duplicate. Archived policies
count as existing and are not automatically restored. Pending imports can also
populate the register after review.
No database migration is required for this endpoint.

## Database tables

| Table | Purpose |
| --- | --- |
| `workspaces`, `user_profiles`, `workspace_memberships` | Workspace identities and explicit account roles |
| `policies` | All 21 source fields as `TEXT`; primary key is `(workspace_id, policy_number)` |
| `policy_metadata` | Typed timestamps, version, archive status, latest applied import |
| `uploaded_files` | Every accepted upload attempt, original filename, hash, storage key, actor, status |
| `imports` | Parser version, source control totals, commit summary and decisions |
| `import_rows` | Original draft values, source page, validation warnings/errors |
| `policy_changes` | Before/after values for manual changes and imports |
| `register_backup_states` | Per-workspace daily Drive backup attempts, verified success and failure status |

All supplied filenames remain in `uploaded_files`. Storage keys are generated IDs,
not user filenames. Identical file content links to its original import while retaining
a separate history entry. Different content with the same filename is a new import.
Failed valid PDFs retain their original if storage succeeded. Raw non-PDF bytes are
not retained. Draft rows have no policy foreign key because a policy may not exist yet.

Future business tables can reference the existing text key:

```sql
CREATE TABLE premium_payments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    policy_number text NOT NULL REFERENCES policies(policy_number),
    payment_reference text NOT NULL
);
CREATE INDEX ON premium_payments(policy_number);
```

Add schema changes as Alembic migrations. Never rename a saved policy number to
merge records; that would change the identifier linking related business tables.

## Use Supabase in production

For a new Supabase project, private GitHub repository, and Render Free deployment,
follow [the complete deployment guide](docs/deployment.md). It includes setup and
read-only verification commands and a password-prompt login helper for API testing.

1. Create a Supabase project and two Supabase Auth users. Obtain their user UUIDs.
2. Create a **private** Storage bucket named `policy-pdfs` (or configure another
   bucket name). The deployment guide's `setup` command can create it privately.
3. Configure deployment environment variables using `.env.production.example`.
   Use the Supabase **session pooler on port 5432** or an accessible direct
   connection. This setup targets a long-running FastAPI process, not the transaction
   pooler on port 6543. Set `APP_ENV=production` explicitly.
4. Keep the database password and `SUPABASE_SECRET_KEY` on the backend. The legacy
   `SUPABASE_SERVICE_ROLE_KEY` is accepted for older configurations. Configure
   approved UUIDs in `ALLOWED_USER_IDS`, the existing owner's UUID in
   `LEGACY_REGISTER_OWNER_ID`, and the actual frontend origin in `CORS_ORIGINS`.
5. Run `.venv/bin/alembic upgrade head` using the production connection. An optional
   `MIGRATION_DATABASE_URL` can supply a distinct migration-owner connection.
6. Use `python -m app.deployment serve` on the hosting service. This runs setup
   checks and migrations before starting Uvicorn on the host's `PORT`.
7. Send the Supabase user's **access token** as the bearer token. ES256/RS256 signatures
   are verified using the project's JWKS. Legacy HS256 projects can configure
   `SUPABASE_JWT_SECRET`. Expiry, issuer, audience and the account allowlist are checked.

Production refuses the development auth mode, local file storage, a localhost
database, missing Supabase settings, and database URLs without SSL. It never
silently falls back to local PostgreSQL. Use certificate verification modes
`verify-ca`/`verify-full` when your deployment provides the required root certificates.

The migration enables RLS on all six application tables and creates no browser-facing
policies. Database operations go through the authenticated FastAPI service, using an
owner/BYPASSRLS database connection. A normal non-owner role without RLS policies cannot
use these tables. Supabase Auth and Storage are separate from this database connection.
Do not put a service-role key or the database connection string in frontend code.

Local data is not automatically copied to Supabase. Migrate the production schema,
then import PDFs through the API. Schedule database exports and separate original-PDF
backups for production; the free plan does not provide the same backup/availability
guarantees as paid hosting.

Connection reference: <https://supabase.com/docs/guides/database/connecting-to-postgres>.
Auth reference: <https://supabase.com/docs/guides/auth/jwts>.

## Database backups

Daily per-workspace Drive backups, manual policy-register ZIP downloads and
reviewed in-app restore: [setup and recovery](docs/daily-register-backups.md).
Apply migration **0012** for uppercase FC Codes; older migration-0011 register ZIPs remain restorable.

For administrator downloads scoped to one workspace or user's owned workspaces,
see the [workspace backup API](docs/workspace-backups.md). It includes application
records and user/workspace mappings; PDFs and Supabase Auth credentials are excluded.

The [Google Drive backup guide](docs/register-backups.md) covers encrypted
whole-database backups, including every workspace, Supabase Auth accounts,
ownership/membership mappings, imports and change history. It includes key setup,
restore verification, weekly scheduling and optional retention. Actual PDF/Storage
file contents and external project configuration remain separate. Old single-register
ZIPs remain supported by the [legacy tools](docs/legacy-register-backups.md).

## Tests

With the local PostgreSQL service running:

```sh
TEST_DATABASE_URL=postgresql+psycopg://policyatlas:policyatlas@localhost:5432/policyatlas \
  .venv/bin/pytest -q
.venv/bin/ruff check app migrations scripts tests
.venv/bin/ruff format --check app migrations scripts tests
```

The integration fixture creates and drops a uniquely named test schema. It does
not truncate application tables. Use a local test database with schema-creation
permission; do not point this at production.

An optional test-only package can also run real PostgreSQL temporarily:

```sh
.venv/bin/python -m pip install -c constraints.txt pgserver
.venv/bin/python scripts/run_tests.py -q
.venv/bin/python scripts/run_tests.py --sample-pdf /path/to/nb.pdf -q
```

`pgserver` is optional and only available on its supported platforms. It is not
required by the production backend. The real sample acceptance check is opt-in;
the test suite otherwise uses synthetic PDFs containing no private policy data.
Running plain `pytest` without `TEST_DATABASE_URL` skips database integration tests.

Family head selection: [usage, API, and migration](docs/family-heads.md).

Add Policy dropdowns, date calendars, and family-member autofill: [usage and API](docs/add-policy.md).

Policy business status and manual Surrender/Death claim choices: [rules, usage, and migration](docs/policy-status.md).
