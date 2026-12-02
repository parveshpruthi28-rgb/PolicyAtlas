# Deploy PolicyAtlas with Supabase and Render

Supabase supplies PostgreSQL, authentication, and private PDF storage. Render runs
the FastAPI process using its native Python runtime. The repository includes
`render.yaml`, a Python 3.12 runtime selection, and `python -m app.deployment` for
setup and verification. Your existing local `.env` remains the local configuration.

## 1. Create a Supabase project

1. Sign up at <https://supabase.com/dashboard> and create a new project on the Free
   plan. Choose a region near your users; the Render configuration uses Singapore.
2. Save the database password in your password manager and wait for the project
   to finish provisioning.
3. Click **Connect** and select the **Session pooler** URI, using port **5432**.
   Keep its exact host, project reference, and username. Replace the password
   placeholder, URL-encoding special characters. Add `?sslmode=require` if missing.
   `postgres://`, `postgresql://`, and `postgresql+psycopg://` prefixes are accepted.
4. Copy the project URL, such as `https://PROJECT_REF.supabase.co`.
5. Under **Settings > API Keys**, copy a backend **secret key** (`sb_secret_...`).
   A publishable key cannot administer private PDF storage. Existing legacy
   `service_role` JWT keys are still accepted through `SUPABASE_SERVICE_ROLE_KEY`.
6. Under **Authentication > Users**, create your two accounts with email and
   password. Confirm their emails (or use the dashboard's email confirmation
   option when creating them). Copy the two user UUIDs for `ALLOWED_USER_IDS`.
   Manage account creation/password entry in Supabase yourself.
7. For self-service registration, enable sign-ups and email confirmation, configure
   custom SMTP, and set your frontend redirect URLs. New users need approval from
   the existing register owner before accessing a register. Keep sign-ups disabled
   if you want to create every account yourself. See [user approvals](user-registration.md).

References: [connection strings](https://supabase.com/docs/guides/database/connecting-to-postgres),
[API keys](https://supabase.com/docs/guides/api/api-keys),
[Auth users](https://supabase.com/docs/guides/auth/managing-user-data).

## 2. Set production configuration without changing local development

From the project root:

```sh
cp -n .env.production.example .env.production
```

Edit `.env.production` using the values from your project:

```dotenv
APP_ENV=production
DATABASE_URL=postgresql://postgres.PROJECT_REF:ENCODED_PASSWORD@SESSION_POOLER_HOST:5432/postgres?sslmode=require
DATABASE_POOL_SIZE=3
FILE_STORAGE=supabase
SUPABASE_URL=https://PROJECT_REF.supabase.co
SUPABASE_SECRET_KEY=sb_secret_YOUR_BACKEND_KEY
SUPABASE_STORAGE_BUCKET=policy-pdfs
AUTH_MODE=supabase
ALLOWED_USER_IDS=["FIRST_USER_UUID","SECOND_USER_UUID"]
CORS_ORIGINS=[]
```

Both `.env` and `.env.production` are ignored by Git. Fill secret values in your
editor and in Render's encrypted environment settings, never in chat or Git.
The database URI and Storage secret key serve different purposes; neither is a
user login token. `CORS_ORIGINS=[]` works for the backend's own Swagger page. Add
the exact frontend origin later when a frontend is hosted separately.

## 3. Initialize and verify Supabase

```sh
.venv/bin/python -m app.deployment setup --env-file .env.production
.venv/bin/python -m app.deployment check --env-file .env.production
```

`setup` verifies the approved confirmed Auth accounts, creates the private
`policy-pdfs` bucket if missing, and applies the Alembic database migrations.
The bucket only accepts PDF uploads up to the configured per-file size. An
existing public bucket is refused; it is not silently changed. Use a dedicated
bucket or make the existing bucket private yourself.

`check` is read-only: it checks the bucket, accounts, migration version, and the
exact 21 TEXT columns in `policies`. Both commands return nonzero on failure
without printing database credentials or API secret keys. A single run can
provision some resources before another check fails; the setup command can be
rerun after the configuration is corrected.

These commands operate on the selected production project. They do not copy
local policies, change the local `.env`, or upload your local PDFs.

## 4. Create a private GitHub repository

1. Create a GitHub account if needed and create an **empty private repository**
   at <https://github.com/new>. Leave initial README/license options unchecked.
2. From the project root, initialize and review the files before committing:

```sh
git init
git branch -M main
git add .
git status --short
git diff --cached --stat
```

The ignore rules exclude `.env` files, private exports under `output/`, uploaded
files under `data/`, temporary files, and the virtual environment. Confirm that
no actual policy data or credentials appear in the staged files. Then run:

```sh
git commit -m "Add PolicyAtlas backend and Supabase deployment"
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
git push -u origin main
```

Replace the repository URL with your own. GitHub may ask you to authenticate.
If the directory is already a Git repository, use its existing branch and remote
instead of initializing another repository or replacing the remote.

## 5. Deploy the backend on Render's Free plan

1. Sign up at <https://dashboard.render.com>, connect GitHub, and grant access to
   this private repository.
2. Choose **New > Blueprint** and select the repository. Render reads the included
   `render.yaml`. It defines one Free Python web service and no additional database.
3. Fill the requested environment variables: `DATABASE_URL`, `SUPABASE_URL`,
   `SUPABASE_SECRET_KEY`, and `ALLOWED_USER_IDS`. Paste the user IDs as a JSON array,
   including brackets and double quotes. The remaining settings have defaults in
   `render.yaml`. For legacy HS256 Auth projects, also add `SUPABASE_JWT_SECRET`.
4. Review the service plan and deploy. The build installs pinned dependencies.
   Startup checks Supabase, applies pending migrations under a database advisory
   lock, and starts Uvicorn on Render's `$PORT`. Reload mode is disabled.
5. Wait for `/ready` to pass and open your assigned HTTPS backend URL.

If entering the service manually instead of using a Blueprint:

| Setting | Value |
| --- | --- |
| Runtime | Python |
| Plan | Free |
| Region | Singapore, or a region close to Supabase |
| Build command | `pip install -c constraints.txt .` |
| Start command | `python -m app.deployment serve` |
| Health check | `/ready` |
| Python version | Uses the repository's `.python-version` (`3.12`) |

The Free plan does not supply a separate pre-deploy migration phase. Migrations
therefore run at startup, including after a cold start, and are serialized across
overlapping deploys. Only one Uvicorn process is started by this configuration.
Incompatible schema changes still need a deliberate rollout strategy.

References: [FastAPI deployment](https://render.com/docs/deploy-fastapi),
[Blueprint format](https://render.com/docs/blueprint-spec),
[free-service limitations](https://render.com/docs/free).

## 6. Sign in and test the deployed API

The local development token does not work in production. Obtain a **user access
token** by signing in to Supabase with one of the two approved accounts.

For initial testing without a frontend, add the public application key from
Supabase's API Keys page to your local `.env.production`:

```dotenv
SUPABASE_PUBLISHABLE_KEY=sb_publishable_YOUR_PUBLIC_KEY
```

Then run locally (replace the example email with the approved account email):

```sh
.venv/bin/python -m app.deployment login --env-file .env.production --email father@example.com
```

Enter the account password at the hidden prompt. The helper prints that user's
temporary access token. It does not print or send the backend secret key for
login, save the password, or bypass the approved-account list.

1. Visit `https://YOUR_SERVICE.onrender.com/ready` and confirm `{"status":"ready"}`.
2. Open `/docs`, authorize using the user access token, upload the sample PDF,
   inspect the preview, and confirm with `{"decisions": []}`.
3. Verify policies through `GET /api/v1/policies`, filenames through
   `GET /api/v1/uploaded-files`, and the original through its authenticated download.
4. Check the six tables in Supabase's Table Editor and the original PDF in the
   private Storage bucket. Re-uploading identical bytes should create another
   history entry without another copy of the policies.

Access tokens expire; sign in again when needed. A later frontend should handle
Supabase sign-in and session refresh. Current local records/PDFs remain local.
To seed production using the sample, upload and commit it against the deployed
API. This does not preserve local edit history; migrating that history needs a
separate database-and-storage migration.

## Free-tier behavior

Render's Free web service sleeps after 15 minutes without inbound traffic and
takes roughly a minute to wake. Supabase can pause a Free project after low
activity over a seven-day period. Resuming a paused Supabase project may be
necessary before the backend can start. These are free-tier limitations, not
guaranteed always-on production hosting.

All persistent policy data and PDFs live in Supabase; the backend does not rely
on its temporary hosting filesystem. Keep database exports and original-PDF
backups separately. No account, repository, paid service, or live deployment is
created merely by adding these configuration files.

### Private API documentation

Hosted `/docs`, `/redoc`, and `/openapi.json` require a separate browser password prompt. Set `API_DOCS_USERNAME` (defaults to `admin`) and a long, unique `API_DOCS_PASSWORD` in Render's encrypted environment settings. Keep the password private to the administrator; do not put it in frontend variables or Git. When the password is unset, hosted documentation returns 404. Restart/redeploy the API after setting or changing it. Local development documentation stays available.

This does not change approved users' UI access. UI users still make authenticated API requests; protecting documentation does not prevent approved users from calling the API directly.

## Additional scheduled health check

`.github/workflows/keep-alive.yml` adds **PolicyAtlas health check** as a backup
to the existing cron-job.org monitor. It calls the public
`https://policyatlas-api.onrender.com/health` endpoint every five minutes, at
minutes 2, 7, 12, and so on. It needs no sign-in password, token, database secret,
checkout or package installation. It retries temporary failures and allows time
for a cold start, then verifies that the response is JSON with `status: ok`.
Jobs have a five-minute limit and do not cancel a check already running.

To activate it:

1. Publish the workflow to the repository's default branch.
2. Run **Actions → PolicyAtlas health check → Run workflow** once and verify success.
3. Set **Settings → Secrets and variables → Actions → Variables →
   `KEEP_ALIVE_ENABLED=true`** to enable scheduled checks. Set it to `false` to
   stop this additional schedule. Manual runs work without the variable.

Keep cron-job.org as the primary health monitor. GitHub's scheduled runs can be
delayed or dropped under load; public-repository schedules can also be disabled
after 60 days without repository activity. This workflow adds redundancy rather
than an uptime guarantee. See [GitHub's schedule documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

The existing daily, weekly, monthly and encrypted database-backup workflows keep
their own schedules and enable variables. They connect directly to PostgreSQL
and Drive, so they do not depend on the Render API being awake.
