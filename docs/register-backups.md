# Whole-database backups to Google Drive

The scheduled job now backs up **the entire database, including Supabase Auth
and every workspace**, as one encrypted `PolicyAtlas-database-….zip.fernet` file.
`BACKUP_WORKSPACE_ID` no longer filters scheduled backups. The workflow file stays
`.github/workflows/register-backup.yml`; its display name is **PolicyAtlas database backup**.
Old per-register ZIPs remain unchanged and can still be restored with the
[legacy register tools](legacy-register-backups.md).

## What is included

- All application tables: policies, metadata, workspaces, user profiles,
  memberships, policy change history, upload records, imports and import rows.
- Supabase `auth` data, including user UUIDs, password hashes and identities.
- Other database schemas/data, including Storage metadata. Future tables are
  automatically included; no per-workspace list is maintained.
- PostgreSQL schema definitions, indexes, constraints, policies, permissions,
  and database role definitions/grants (without database role passwords).
- A manifest containing PostgreSQL/migration versions, table row counts and
  file checksums. Counts and the database dump share one repeatable-read snapshot.
- `recovery.json` with selected app settings when `BACKUP_APP_CONFIG_JSON` is set.

Actual uploaded PDF/Storage file contents are excluded. Database rows may refer
to missing files after recovery; this does not prevent recovering policy registers.
Supabase project configuration, API keys, SMTP/provider credentials, and external
Vault/column-encryption root keys are also separate from the database. If Vault
or encrypted columns are used, preserve their root key separately; ciphertext
alone is insufficient for recovery.

The archive is encrypted and authenticated using the standard `cryptography`
Fernet implementation. **Keep an independent offline copy of the encryption key.**
Losing it makes these backups unrecoverable. Never put it inside the backup ZIP,
the Drive backup folder, Git, or a chat message. The implementation bounds both
the decrypted ZIP and its total uncompressed contents to 256 MiB; larger backups
fail explicitly and require a streaming format before increasing database size.

## One-time setup

Keep the existing Google authorization, private Drive folder, and secrets
`GOOGLE_DRIVE_TOKEN_JSON` / `GOOGLE_DRIVE_FOLDER_ID`. The
[Google setup instructions](legacy-register-backups.md#1-finish-google-setup)
remain valid for a new installation. There is no new Drive sharing permission.

Install the Python runtime and PostgreSQL client tools. Production currently
uses PostgreSQL 17, and the workflow installs PostgreSQL 17 clients from the
official PostgreSQL Apt repository on Ubuntu 24.04. It configures the signed
repository explicitly because the default Ubuntu package sources may not provide
version 17. The job logs the installed client versions before exporting. Recheck
the client version when upgrading the database. A dump made with a newer client may
require that newer PostgreSQL version for a clean restore, even if the source
server was older.

```sh
.venv/bin/python -m pip install -c constraints.txt .
.venv/bin/python -m app.database_backup keygen \
  --output .backup-secrets/database-backup.key
```

Key generation refuses to overwrite an existing key. The key file is owner-only
(`0600`), and its new parent directory is private (`0700`). Copy it to your
password manager or offline recovery storage before relying on this backup.

Configure GitHub Actions secrets:

| Secret | Purpose |
| --- | --- |
| `BACKUP_DATABASE_URL` | Trusted PostgreSQL direct/session connection with access to the complete database, including Auth |
| `BACKUP_ENCRYPTION_KEY` | Contents of the private encryption-key file |
| `BACKUP_APP_CONFIG_JSON` | Recommended recovery settings described below |
| `GOOGLE_DRIVE_TOKEN_JSON` | Existing Google OAuth authorization |
| `GOOGLE_DRIVE_FOLDER_ID` | Existing private Drive folder |

The old backup role with SELECT access to only four public tables is insufficient.
Use an authorized owner/BYPASSRLS connection that can read every required schema,
or have the database administrator provision a dedicated role with the necessary
read privileges. Use SSL and direct/session pooling, not transaction pooling on
port 6543. Export transactions and PostgreSQL backup subprocesses are read-only.
Permission failures abort the backup; tables are not silently skipped.

Set the encryption secret without displaying it:

```sh
gh secret set BACKUP_ENCRYPTION_KEY < .backup-secrets/database-backup.key
```

`BACKUP_APP_CONFIG_JSON` accepts only `ALLOWED_USER_IDS`, `ACCOUNT_ADMIN_USER_IDS`,
`LEGACY_REGISTER_OWNER_ID`, `SUPABASE_URL`, `SUPABASE_STORAGE_BUCKET`, and
`AUTH_MODE`. It must not contain database passwords, API keys, or SMTP credentials.
For example, use the actual UUIDs in a private JSON file:

```json
{
  "ALLOWED_USER_IDS": ["FIRST_USER_UUID", "SECOND_USER_UUID"],
  "LEGACY_REGISTER_OWNER_ID": "FIRST_USER_UUID",
  "AUTH_MODE": "supabase"
}
```

```sh
gh secret set BACKUP_APP_CONFIG_JSON < .backup-secrets/recovery-config.json
```

Keep this configuration current when adding/removing approved users. If absent,
the database backup still includes accounts and memberships, but the recovered
app's allowlist must be reconstructed separately. A new Supabase project also
requires its own URL/API keys and restored Auth settings.

## Run and verify

Push the updated code/workflow to the default branch. Run **Actions → PolicyAtlas
database backup → Run workflow**. `REGISTER_BACKUP_ENABLED=true` keeps the existing
Sunday 03:17 Asia/Kolkata schedule. This works while your computer is off.

The job verifies encryption authentication, package checksums, dump readability,
and data entries for every inventoried physical table before upload. Partition
parents are counted but their data lives in their partition tables. Drive upload
success requires matching file size and content checksum. No ZIP, key, or dump
is uploaded as a GitHub artifact; logs contain only counts and the Drive file ID.

For local commands, explicitly set `BACKUP_DATABASE_URL` in your shell/secret
manager; the CLI never reads application `.env` files automatically. Load the key
without displaying it:

```sh
export BACKUP_ENCRYPTION_KEY="$(cat .backup-secrets/database-backup.key)"
.venv/bin/python -m app.database_backup export \
  --output backups/database.zip.fernet
.venv/bin/python -m app.database_backup check \
  --archive backups/database.zip.fernet
```

`python -m app.database_backup run` exports and uploads in one operation using the
configured Google secrets. The former `python -m app.register_backup run` command
delegates to this new whole-database command too. Manual legacy `export`/`restore`
commands remain available for the old two-CSV archives.

Optional `BACKUP_RETENTION_ENABLED=true` keeps the four most recent full-database
backups plus one from each of the three most recent previous months with backups.
Retention runs only after a verified upload. It only moves matching, tagged
whole-database encrypted backups to Drive Trash. Legacy per-register backups and
unrelated files are never pruned by the new job.

## Recovery procedure

**Always rehearse in a separate disposable project/database first.** A successful
upload is not proof of a successful account/login restore.

Download the encrypted backup and use its matching key. The commands below assume
you saved it as `backups/downloaded.zip.fernet`; otherwise replace that path with
the actual filename from Drive. `check` and `unpack` use local files only and do
not require database or Drive credentials. Load the key in the same terminal:

```sh
export BACKUP_ENCRYPTION_KEY="$(cat .backup-secrets/database-backup.key)"
.venv/bin/python -m app.database_backup check --archive backups/downloaded.zip.fernet
.venv/bin/python -m app.database_backup unpack \
  --archive backups/downloaded.zip.fernet --output-dir backups/recovery-test
```

`unpack` only writes private files into a new directory; it never connects to a
database. It refuses an existing output directory and validates before writing.
The resulting `database.dump`, `roles.sql`, `manifest.json`, and `recovery.json`
contain sensitive data. Keep that directory private and remove it after rehearsal.

For a new empty **plain PostgreSQL test database** with the source extensions
available, have an administrator create the required roles and use a matching
`pg_restore` client. Set connection parameters/password privately via libpq
environment or a password file. Confirm the host and database are disposable:

```sh
pg_restore --single-transaction --exit-on-error --no-owner --no-privileges \
  --dbname policyatlas_disposable_restore backups/recovery-test/database.dump
```

The real Supabase dump includes platform extensions and schemas. A fresh hosted
Supabase project **already contains managed Auth/Storage schemas and roles**;
blindly applying this full dump would conflict with them. An administrator must
reconcile the existing managed schema and restore the application definitions
and Auth/data using the [Supabase logical restore procedure](https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore).
The dump can be inspected/converted to SQL with `pg_restore --file`, or individual
schemas/sections selected for that reviewed restore. Do not automatically replay
`roles.sql`, drop managed schemas, ignore errors, or restore over live production.
Preserve database policies/grants when configuring the hosted destination; the
`--no-privileges` option above is only for the isolated test restore.

After a restore:

1. Compare every manifest table count against the recovered database. Check Auth
   users/identities, workspace ownership/memberships and policy workspace IDs.
2. Preserve original Auth UUIDs. Recreating accounts with new UUIDs breaks their
   connection to the saved memberships.
3. Configure destination project keys, Auth/SMTP/providers, app allowlist and
   designated legacy owner. Reconfigure any external encryption root keys.
4. Sign in with two recovered accounts and verify that each sees only its own
   register. Check policy values, versions, flags and change history. Existing
   sessions may need fresh sign-in in the new project.
5. Expect missing PDFs unless separately backed up; file metadata does not
   recreate Storage object contents.

Automated tests perform an actual encrypted export/decrypt/restore into disposable
PostgreSQL using synthetic Auth accounts, identities and two workspaces, then
verify account IDs/password hashes and authenticated API isolation. This is not
a substitute for a hosted Supabase login rehearsal with real project settings.

## Developer verification

```sh
.venv/bin/python scripts/run_tests.py -q tests/test_database_backup.py tests/test_register_backup.py tests/test_setup_backup_drive.py
.venv/bin/ruff check app scripts tests migrations
```

References: [Supabase backup scope](https://supabase.com/docs/guides/platform/backups),
[account/schema recovery](https://supabase.com/docs/guides/platform/clone-project),
[PostgreSQL pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html).
