# Policy register backups to Google Drive

Each backup contains one workspace's full policy register for every agency, including archived
policies: all 21 text fields, timestamps, versions, and commission flags. It is a
ZIP containing `policies.csv`, `policy_metadata.csv`, and a manifest with row counts,
SHA-256 checksums, and migration versions. Text, leading zeroes, blank strings,
Unicode, and multiline addresses survive a restore.

This is a register backup. Original PDFs, upload/import records, change history,
Supabase Auth accounts, and Storage objects require separate backups.
`last_import_id` is omitted because the corresponding imports are not included.
The ZIP is not encrypted; keep the Drive folder private.

Archives record their workspace ID and name. `export --workspace-id UUID` selects
a register; `BACKUP_WORKSPACE_ID` selects the scheduled job's register. Both default
to the existing register owned by the designated legacy owner. Schedule separate
runs with different workspace IDs to back up other users' registers. Retention
only prunes backups belonging to the selected workspace.

## 1. Finish Google setup

In your **PolicyAtlas Backups** Google Cloud project:

1. Enable Google Drive API and configure Google Auth Platform branding/audience.
2. In **Data Access**, add only `https://www.googleapis.com/auth/drive.file`.
3. In **Audience**, change publishing status to **In production** before authorizing.
   External apps in Testing receive refresh tokens that expire after seven days
   when requesting this scope. Production refresh tokens can still be revoked or
   expire, so monitor failed backup runs.
4. In **Clients**, create a **Desktop app** named **PolicyAtlas Backup Setup**.
   Download its JSON outside the repository, for example into Downloads.

References: [Google's Python setup guide](https://developers.google.com/workspace/drive/api/quickstart/python),
[drive.file permissions](https://developers.google.com/workspace/drive/api/guides/api-specific-auth),
[refresh token expiration](https://developers.google.com/identity/protocols/oauth2#expiration).

## 2. Authorize locally once

Run these commands from the repository root, substituting the downloaded file path:

```sh
.venv/bin/python -m pip install -c constraints.txt -e '.[backup]'
.venv/bin/python scripts/setup_backup_drive.py \
  --credentials '/absolute/path/to/downloaded-client.json'
```

Sign in to the Google account that will store the backups and approve access.
The helper creates a **PolicyAtlas Backups** folder without adding any sharing
permissions. It writes these local files without printing their contents:

- `.backup-secrets/drive-token.json` — authorization, including the refresh token.
- `.backup-secrets/drive-folder-id.txt` — destination folder ID.

The directory has owner-only access (`0700`); files have owner-only read/write
permissions (`0600`). Git ignores this directory, `backups/`, and common client
credential filenames. Never commit credentials or paste them into chat.

If setup is interrupted after sign-in, rerun the same command; saved authorization
and the existing folder are reused. For revoked/expired authorization, rerun with
`--reauthorize`, use the same Google account/client, then update the GitHub token
secret. The existing folder is preserved.

## 3. Configure database access and GitHub secrets

Use Supabase's **Session pooler**, port **5432**, with `sslmode=require` (or a
certificate-verifying SSL mode). It supports IPv4 connections from external
runners. Copy the connection details from your own project's Connect panel and
URL-encode special characters in the password. Do not use transaction pooling.

The exporter reads `public.workspaces`, `public.policies`, `public.policy_metadata`, and
`public.alembic_version` in one read-only, repeatable-read transaction. RLS must
not hide records: use an owner/BYPASSRLS connection. The exporter fails when RLS
would filter rows rather than silently producing an incomplete backup.

Prefer a dedicated database login with BYPASSRLS and SELECT grants limited to
these four tables. From an administrative `psql` session, this example creates
such a role; `\password` prompts locally so the password is not in SQL history:

```sql
CREATE ROLE policyatlas_backup LOGIN NOINHERIT BYPASSRLS;
\password policyatlas_backup
GRANT CONNECT ON DATABASE postgres TO policyatlas_backup;
GRANT USAGE ON SCHEMA public TO policyatlas_backup;
GRANT SELECT ON public.workspaces, public.policies, public.policy_metadata, public.alembic_version
  TO policyatlas_backup;
ALTER ROLE policyatlas_backup SET default_transaction_read_only = on;
```

Use that login in the pooler's username, retaining the project reference suffix
shown in Supabase's connection string. BYPASSRLS requires an authorized database
administrator and does not itself grant table access. If your environment prevents
creating such a role, use the trusted owner connection initially. Never grant this
role to browser-facing roles. Recheck grants when changing the schema.

In GitHub **Settings → Secrets and variables → Actions**, add repository secrets:

| Secret | Value |
| --- | --- |
| `BACKUP_DATABASE_URL` | Supabase PostgreSQL connection for reading the register |
| `GOOGLE_DRIVE_TOKEN_JSON` | Entire contents of `.backup-secrets/drive-token.json` |
| `GOOGLE_DRIVE_FOLDER_ID` | Contents of `.backup-secrets/drive-folder-id.txt` |

Alternatively, GitHub CLI reads the files directly without displaying secrets:

```sh
gh secret set BACKUP_DATABASE_URL
gh secret set GOOGLE_DRIVE_TOKEN_JSON < .backup-secrets/drive-token.json
gh secret set GOOGLE_DRIVE_FOLDER_ID < .backup-secrets/drive-folder-id.txt
```

The first command prompts for the database URL. Run these inside the intended
repository. No production environment files are read by the backup command.

References: [Supabase database connections](https://supabase.com/docs/guides/database/connecting-to-postgres),
[GitHub Actions secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets).

## 4. Run manually and verify restoration

Push the backup code and `.github/workflows/register-backup.yml` to the default
branch. In GitHub **Actions → Policy register backup → Run workflow**, run it
manually. The job validates the ZIP's counts/checksums and verifies Drive's returned
size and MD5 checksum after uploading. Logs show counts and the uploaded file ID,
without policy values, database credentials, or OAuth tokens. ZIPs are not attached
as GitHub artifacts.

Open the private Drive folder, download the ZIP into `backups/`, then validate it:

```sh
.venv/bin/python -m app.register_backup check --archive backups/downloaded.zip
```

Test restoration into a **new temporary local PostgreSQL database**, with the
same migration version as the backup. Use the matching Git checkout if necessary.
For example, after creating a disposable local database named `policyatlas_restore`:

```sh
export RESTORE_DATABASE_URL='postgresql+psycopg://localhost/policyatlas_restore'
MIGRATION_DATABASE_URL="$RESTORE_DATABASE_URL" .venv/bin/alembic upgrade head
.venv/bin/python -m app.register_backup restore \
  --archive backups/downloaded.zip --confirm RESTORE_EMPTY_REGISTER
BACKUP_DATABASE_URL="$RESTORE_DATABASE_URL" .venv/bin/python -m app.register_backup \
  export --output backups/restored-check.zip
```

Compare `tables` in the two ZIP manifests: both row counts and both SHA-256 hashes
must agree. `created_at` differs between exports. Check several policies through
the app against the restored database, including archived policies and leading
zeroes. Restore refuses any nonempty application table or mismatching migration
version and inserts in one transaction, so failures do not leave partial data.
It never deletes existing records. Stop the test app before discarding the
disposable database.

Restore targets the workspace recorded in the archive, which must already exist.
For a different target, use the target account's automatically created empty register and pass
`--workspace-id TARGET_UUID` to both restore and the verification export. For a
disposable database created with migrations, the existing-register workspace ID
is `00000000-0000-0000-0000-000000000001`. Emptiness checks apply to the target
workspace; records in other workspaces are preserved. Restore does not grant
account access or make additional workspaces available in the app.

For a local export, set `BACKUP_DATABASE_URL` through your local shell or secret
manager, then run:

```sh
.venv/bin/python -m app.register_backup export --output backups/register.zip
```

Existing output files are never overwritten. CSVs are intended for restoration;
import columns as text when inspecting them in a spreadsheet to preserve values.

## 5. Enable scheduling and optional retention

After the manual upload and downloaded-ZIP restore test succeed, add repository
**Variables** under the same Actions settings:

| Variable | Value / behavior |
| --- | --- |
| `REGISTER_BACKUP_ENABLED` | `true` enables the weekly schedule |
| `BACKUP_RETENTION_ENABLED` | Optional `true` enables retention after a verified upload |

The prepared schedule is **Sunday 03:17 Asia/Kolkata**, equivalent to Saturday
21:47 UTC (`47 21 * * 6`). Change the cron before enabling if you prefer another
time. GitHub may delay scheduled jobs; your computer can be off. Without the
enable variable, scheduled runs are skipped and manual runs still work.

Retention keeps the four most recent backups plus the latest backup in each of
the three most recent previous calendar months with available backups. It always
protects the just-uploaded backup. Only matching app-tagged ZIPs in the configured
folder are moved to Drive Trash; other files are untouched. Manual runs also
count among the four recent backups. Leave retention unset to keep everything.

Watch GitHub Actions failures and periodically repeat a downloaded-ZIP restore
test. To pause scheduling, set `REGISTER_BACKUP_ENABLED` to `false`. To pause
cleanup independently, set `BACKUP_RETENTION_ENABLED` to `false`.

## Developer checks

```sh
.venv/bin/python scripts/run_tests.py tests/test_register_backup.py tests/test_setup_backup_drive.py -q
.venv/bin/ruff check app scripts tests migrations
.venv/bin/ruff format --check app scripts tests migrations
```

Integration tests use isolated temporary PostgreSQL and synthetic policy data.
No production connection or real Google account is needed for the tests. Install
the `backup` extra to run the mocked OAuth-helper tests as well.
