# Background import saving

Final confirmation starts a background save for NB statements, commission bills,
address lists, FPR uploads and Excel policy lists. The request returns promptly;
the policy save continues independently of the browser connection. A separate
progress popup opens immediately. Its **Close** button becomes available once the
server accepts the save; closing the popup leaves the job running in the background.
Escape and outside clicks do not dismiss it accidentally. The popup also closes
automatically on success or failure, returning to the review receipt or error.
Refreshing or closing the browser does not cancel the save; return through
**Uploaded files → Review** to recover its progress or final receipt.
Once confirmed, there is no Cancel action. Apply/Skip choices cannot be changed
while saving, and the active import cannot be discarded or started a second time.

The progress popup shows validation/checking, processed rows, percentage and elapsed
time. The percentage comes from completed write batches, stays below 100% until
the database transaction commits, and does not imply that partial policy changes
have been published. All policies, FC Codes, audit entries and the successful job
receipt commit together. A failed save rolls back all of those changes.

Remaining time is approximate. It uses observed time per processed row during the
write phase; validation, waiting for locks and final commit show their phase rather
than inventing a countdown. Short imports may finish before a progress poll.
Polling errors do not mean the job was cancelled. Reconnect or reopen the review
to check the persisted result. A failed save shows the error and requires an
explicit retry; refresh and review current versions before retrying stale updates.

## API

- `POST /api/v1/imports/{id}/save` accepts the same `decisions` body as `/commit`
  and returns HTTP 202 with the job status. Repeated submissions while active reuse
  the existing job and its original choices. A committed import returns its saved
  receipt without inserting policies again.
- `GET /api/v1/imports/{id}/save` returns the latest job or `null` before the first
  save. Fields include `status`, `phase`, `percent`, `processed_rows`, `total_rows`,
  `elapsed_seconds`, nullable `eta_seconds`, `result` and `error`.
- Job states are `queued`, `running`, `succeeded` and `failed`. Access is scoped to
  the authenticated user's register. Only the first two states are polled regularly.
- The existing synchronous `/commit` endpoint remains compatible for API callers.
  It rejects attempts to commit an import already saving in the background.

## Deployment and recovery

Apply migration **0014** and deploy the backend before the frontend. Render's
existing `python -m app.deployment serve` command applies the migration on startup.
For local deployment run `.venv/bin/alembic upgrade head`. No new dependency,
external queue service or secret is required. `DATABASE_POOL_SIZE` must be at least
**3** (the existing default): one connection for the save, one reserved for visible
progress, and capacity for API reads.

Each API process starts one worker during application lifespan. Jobs and reviewed
choices persist in PostgreSQL. Session advisory locks prevent multiple processes
from executing the same job. If the process stops before committing, PostgreSQL
rolls back the policy transaction and a worker recovers the unfinished job when
service resumes, rechecking policy versions and conflicts. A previously successful
transaction already contains the completed job receipt and is never replayed.

Current encrypted application backups include the job table. Older backups remain
readable. Policy register ZIPs retain their existing record-only layout; restoring
one does not start an import job. Upload parsing and previews remain request-based.
