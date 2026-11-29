# Daily policy register backups and ZIP restore

Each workspace receives its own full policy register backup every day at
**03:30 Asia/Kolkata**, when the GitHub Actions schedule is enabled. The job runs
in GitHub, so your computer can be off. Scheduled execution can be delayed by
GitHub. A daily backup gives a recovery point as of its snapshot, not every change
made afterwards.

The existing weekly encrypted whole-database backup remains separate and unchanged.
It is still needed for accounts, import/change history and disaster recovery.

## App controls

Register owners can open **Actions → Policy register backups** to see the last
verified daily Drive backup, download a fresh ZIP, or upload a ZIP for restoration.
**Upload Excel policy list** also offers a link to the ZIP restore flow. Ordinary
Excel imports continue to accept `.xlsx` and use their usual import rules.

Manual downloads include the entire workspace across all agencies, searches and
filters, including archived records. The ZIP contains:

- `policies.csv`: every saved policy field, including separate base/total premiums.
- `policy_metadata.csv`: FC Codes, timestamps, versions, manual status, archive
  timestamps and commission flags.
- `families.csv`: chosen family heads, selection revisions and selection details.
- `manifest.json`: format version, workspace identity, FC allocation high-water
  mark, migration versions, row counts and SHA-256 checksums.

The format is `policyatlas-policy-register-v2`. From migration **0012**, FC Codes
in new backups use uppercase (`FC00001`).
The restore flow also accepts v2 ZIPs from migration **0011**: it validates their
original checksums and family relationships, then converts lowercase FC Codes and
family-head hashes to uppercase during restore. Original ZIP contents are not edited.

CSV cells use the existing backup escaping convention: `\N` represents null;
a leading backslash is doubled.
Blank strings, leading zeros, Unicode, embedded newlines and exact text values
are preserved. Keep the ZIP intact; opening and resaving its CSVs in Excel can
alter identifiers. These ZIPs are **not encrypted** and contain personal policy
data. Keep the Drive destination private. A folder inherits its parent's sharing;
the job does not add permissions or connect each user's personal Google account.

Uploaded file bytes, uploaded-file records, imports, audit/change history, Auth
accounts, workspace memberships and project configuration are excluded. Source
page text is retained, but `last_import_id` is omitted because the original import
is not restored. Legacy two-CSV ZIPs and encrypted administrator/database backups
are different formats and cannot be uploaded through this restore action.

## Restore a register

1. Download the desired workspace's dated ZIP from Drive, or use a manual download.
2. Open **Policy register backups**, choose the ZIP directly and click **Review backup**.
3. Check its source workspace, date, policy count, archived count and family-head
   count, and the destination register.
   **Restart FC Codes from FC00001** is selected by default. Families
   receive uppercase codes in saved FC number order (`FC00001`, `FC00002`, …).
   Members (including archived policies) and chosen heads stay together. The
   review shows the next code that a newly added family will receive.
   Clear this option only if you want to keep the backup's saved codes and counter.
4. If the destination is empty, select the confirmation checkbox and click
   **Restore policy register**.
5. To replace a nonempty register, choose **Delete existing data before restoring**.
   Review the count of existing policies (including archived), chosen family heads
   and change history entries that will be deleted. Acknowledge replacement,
   click **Restore policy register**, then confirm the final deletion alert with
   **Delete data and restore backup**. Canceling the alert leaves the data intact.

The owner can intentionally restore a backup from another workspace into their
own register; the ZIP never selects the destination or grants membership.
Editors/viewers cannot export or restore through these endpoints. The destination
must be empty unless replacement is explicitly selected and confirmed. Replacement
permanently removes that register's policies (including archived), metadata, family
selections and policy change history before inserting the backup. Uploaded files,
import records, accounts and memberships remain. Other registers are untouched.
You can download the current register before proceeding. Merging/conflict
resolution is not supported.

The server validates every CSV, checksum, count, policy identifier, metadata
relationship and family-head membership before writing. Commit verifies the same
ZIP hash shown at review and rechecks emptiness under write locks, or verifies
that the existing register and history still match the replacement preview. A new
policy, edit or family change requires a fresh review before deletion. Deletion,
all inserts and FC counter updates share one transaction. A failed restore rolls back
the deletion too, preserving the previous register and change history;
simultaneous restores cannot both commit. If the response is interrupted, refresh
the register and review again before retrying.

By default, **Restart FC Codes from FC00001** resets assignments and the
destination counter to the restored family count. For example, restoring two
families assigns `FC00001` and `FC00002`; the next new family receives `FC00003`.
An empty backup resets the counter to zero, so the next family receives `FC00001`.
Family memberships and chosen heads are preserved. The original backup ZIP is unchanged.
If you clear this option, saved FC assignments are preserved and future allocations
continue above both the backed-up counter and any larger destination counter.
**Delete all policies** also resets the current register's counter for ordinary
PDF/Excel reuploads. ZIP restores restart numbering by default as well.

Limits are **16 MiB ZIP**, **64 MiB expanded**, and **25,000 policies**. Export
fails explicitly rather than truncating an oversized register. ZIP paths are
never extracted. Only the four expected entries are accepted. The effective HTTP
request limit is also subject to `MAX_BATCH_BYTES`. Restore currently requires
matching app migration versions; future schema changes need an explicit backup
migration rather than silently dropping fields.

The supported exception is migration 0011 → 0012, which converts FC Code case
without dropping fields. Explicit family-head choices are restored from
`families.csv`; automatic heads for families with one unarchived policy are
recomputed from the restored assignments and do not require a saved head row.

## Enable daily backups

1. Deploy backend and frontend together and apply migration **0013** using the
   normal deployment process. No tables are created at API startup.
2. Reuse the existing [Drive setup](legacy-register-backups.md#1-finish-google-setup)
   and GitHub secrets `BACKUP_DATABASE_URL`, `GOOGLE_DRIVE_TOKEN_JSON`, and
   `GOOGLE_DRIVE_FOLDER_ID`. The database connection must read all workspaces
   without RLS filtering, and insert/update `register_backup_states`. A SELECT-only
   or default-read-only backup role is insufficient for recording status. Use a
   trusted backend/maintenance connection and SSL; never browser credentials.
3. Push `.github/workflows/daily-register-backup.yml` to the default branch and run
   **PolicyAtlas daily register backups → Run workflow**.
4. Check the Drive files and restore a downloaded ZIP into a disposable empty
   register. Confirm policies, families and next FC allocation.
5. Set repository variable **`REGISTER_DAILY_BACKUP_ENABLED=true`** to enable the
   daily schedule. Manual workflow runs work without that variable.

The job creates/reuses tagged folders under the existing configured destination:

```text
PolicyAtlas Backups/
  Policy Registers/
    Workspace name — workspace UUID/
      PolicyAtlas-register-2026-11-20T22-00-00Z.zip
```

Folder identity uses the workspace UUID and private app tags, so identical names
and later renames do not mix registers. Every database workspace is backed up,
including empty and older workspaces. Register ownership changes do not duplicate
the backup per account. Each archive is read from one repeatable-read database
snapshot, including family heads and the FC high-water mark. The ZIP validates
before upload; remote size and MD5 must match before success is recorded.

One failed workspace does not stop attempts for the others. Any failure makes the
workflow fail, so enable GitHub Actions failure notifications. The app retains
the last successful timestamp even after a later failure. `running` without a
recent success can indicate an interrupted/timed-out workflow; consult its logs.
Manual downloads do not update daily Drive status. Status belongs only to the
requesting owner's register and does not expose other workspaces or Drive IDs.

Retention is enabled by default. After a verified upload, it keeps the newest
backup on each of the **30 latest dates with backups**, plus the newest backup in
each of the **12 latest earlier months with backups**, using Asia/Kolkata dates.
The just-uploaded file is always protected. Only matching format/workspace tags
and filenames inside that workspace folder are moved to Drive Trash. Other
workspaces, legacy archives, whole-database backups and unrelated files are never
pruned. Set **`REGISTER_DAILY_RETENTION_ENABLED=false`** to keep everything.
A retention failure fails the job but retains the verified-upload success time.

For local maintenance, explicitly supply the same three secrets in the environment
and run `.venv/bin/python -m app.daily_register_backup run`. The CLI never reads
application `.env` files. It does not log policy values, Google tokens or database
credentials. The daily job uses a database advisory lock to prevent concurrent
runs; it requires two database connections.

The folder search uses Google's documented [parent and app-property queries](https://developers.google.com/workspace/drive/api/guides/search-files).

## API and verification

- `GET /api/v1/register-backups/download`: own complete register ZIP.
- `GET /api/v1/register-backups/status`: own daily Drive backup status.
- `POST /api/v1/register-backups/preview`: multipart `file`; returns summary, ZIP
  SHA-256, existing row counts and `register_revision` for replacement review.
- `POST /api/v1/register-backups/restore`: multipart `file`, `expected_sha256`, and
  `confirmation=RESTORE_EMPTY_REGISTER` for an empty register. Replacement requires
  `replace_existing=true`, `confirmation=REPLACE_EXISTING_REGISTER` and
  `expected_register_revision` from the preview. Replacement is off by default.
  `restart_fc_codes` defaults to `true`: renumber restored families from `FC00001`
  and reset the destination counter. Send `false` explicitly to preserve saved
  FC assignments and the allocation high-water mark.

All endpoints require normal authentication and ownership of the personal register.
They do not accept a destination workspace selector.

```sh
.venv/bin/python scripts/run_tests.py -q tests/test_policy_register_backup.py tests/test_register_backup.py tests/test_workspace_backup.py tests/test_workspaces.py
.venv/bin/ruff check app migrations scripts tests
cd frontend
npm test
npm run build
```

Integration tests use disposable PostgreSQL and synthetic policies. Drive calls
are mocked; no live upload, migration, pruning or production restore is performed
by automated verification.

From migration **0013**, newly allocated families use at least five digits (`FC00001`). Existing codes and family memberships are preserved. Deleting all policies resets allocation to `FC00001`; ZIP restores restart at that code by default. Backups from migrations 0011 and 0012 remain supported.

## Weekly and monthly workspace recovery points

The same full register export now supports three separate schedules in Asia/Kolkata:

| Schedule | Time | Retention | GitHub repository variable |
| --- | --- | --- | --- |
| Daily | Every day, 03:30 | Existing 30 daily dates and 12 earlier months | `REGISTER_DAILY_BACKUP_ENABLED=true` |
| Weekly | Sunday, 04:00 | Latest 13 distinct weeks | `REGISTER_WEEKLY_BACKUP_ENABLED=true` |
| Monthly | 1st, 04:30 | Latest 12 distinct months | `REGISTER_MONTHLY_BACKUP_ENABLED=true` |

Every workspace is discovered automatically, including newly created workspaces. Weekly and monthly ZIPs are placed in `Weekly` and `Monthly` subfolders under that workspace's existing folder in `Policy Registers`. Daily files stay in their existing location. Cleanup is isolated by folder, workspace, and cadence, and only runs after a verified upload. The newest upload is always protected. The app displays the latest scheduled register backup result across these schedules.

Publish the workflow files to the default GitHub branch, set the enable variables under repository **Settings → Secrets and variables → Actions → Variables**, and run each workflow manually once to verify it. The weekly and monthly workflows use the existing database and Drive secrets; no new credentials are needed. Their manual **Run workflow** action works without enabling the schedule. `REGISTER_WEEKLY_RETENTION_ENABLED=false` or `REGISTER_MONTHLY_RETENTION_ENABLED=false` disables the corresponding cleanup. These workflows do not change the separate encrypted database backup.

The monthly workflow checks the India calendar date after its UTC schedule triggers on the 28th–31st, so February and varying month lengths still target the 1st in India. GitHub may delay scheduled starts. For manual runs, the current date does not restrict execution.
