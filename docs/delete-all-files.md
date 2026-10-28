# Delete all uploaded files (backend only)

`DELETE /api/v1/maintenance/files` permanently deletes every tracked uploaded
PDF, upload-history row, import, and extracted import row across all agencies.
This includes duplicates, failed uploads, committed imports, pending reviews,
and discarded imports. It has no UI button and uses the normal approved-user
bearer authentication.

Saved policies, archived policies, commission flags, policy versions, and audit
before/after snapshots remain. The API clears `policy_metadata.last_import_id`
and `policy_changes.import_id` because their imports no longer exist. History
still shows the action and actor, but the source filename/document link is gone.
Do not use this endpoint if you need to retain source PDFs or import history.

## Usage

1. Obtain the **unfiltered** `total` from `GET /api/v1/uploaded-files?limit=1`.
   It counts all upload-history entries, including duplicates and failed uploads;
   do not use the number of unique PDFs or policies.
2. Authenticate in Swagger at `/docs`, then run the delete operation with:

```json
{
  "confirmation": "DELETE_ALL_FILES",
  "expected_file_count": 12
}
```

Replace `12` with the current total. A changed count returns 409 before deleting
anything. Invalid confirmation, missing count, a negative/noninteger count, or
extra fields return 422. Normal authentication failures return 401/403.

A successful response reports `deleted_files`, `cleared_storage_paths`,
`deleted_imports`, `deleted_import_rows`, `detached_policy_metadata`, and
`detached_policy_changes`. `cleared_storage_paths` counts unique tracked PDF
paths processed, including any PDFs already absent from storage. Shared PDFs
are processed once. An empty library accepts a count of zero.

After success, old downloads and import APIs return 404. Refresh the workspace
for updated file counts. Re-uploading a previous PDF produces a fresh preview;
existing policies are still matched by policy number and may be unchanged or
require review. This operation does not reset policies.

## Storage and failure handling

Local deletion is restricted to tracked paths inside the configured upload
folder. Supabase deletion uses the [Storage deletion API](https://supabase.com/docs/guides/storage/management/delete-objects)
in batches of 100 paths with server credentials. It does not empty or delete the
bucket and does not touch untracked files, other buckets, repository PDFs, or
files in Downloads. Existing empty local subdirectories may remain.

PostgreSQL and file storage cannot share an atomic transaction. The API validates
the count and performs database changes within a transaction before requesting
storage deletion. Database constraint conflicts therefore prevent PDF deletion.
It commits only after storage reports success. If deletion fails partway through,
it returns 503 and rolls back database changes, retaining references for retry;
some PDFs may already be gone. Recheck the count and retry the same operation.
Already absent PDFs are tolerated. A connection loss after a successful commit
can also make the outcome uncertain; check the file-list total before retrying.

Cleanup serializes with other cleanup requests and coordinates with uploads,
commits, discards, downloads, and policy writes. A newly started upload can run
after cleanup and create new history. An upload interrupted between its history
creation and parsing returns 409 asking for a fresh upload rather than creating
an orphan PDF. Run this maintenance operation when the workspace is idle.

No migration or new environment variables are required. Deploy the updated
backend before using it. This endpoint is independent of
`DELETE /api/v1/maintenance/policies`, which still keeps file/import history.
