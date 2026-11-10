# FC Codes

Each policy has its own **FC Code**, such as `fc001`, `fc002`, or `fc003`.
It is an automatic policy reference, separate from **F Code**, which still groups
family members. F Codes stay manually entered or supplied by the PDF; blank
F Codes stay blank. Two relatives can share an F Code while having different
FC Codes. A later PDF's family code cannot overwrite a policy's FC Code.

## Everyday use

- The policy register shows an **FC Code** column, which can be hidden using
  **Columns**. Register search includes FC Codes.
- Policy details show FC Code as read-only. Add Policy shows **Assigned
  automatically when saved** until the new policy is saved.
- New policies created manually, from NB statements, or from commission bills
  receive a code on save. Uploading, previewing, skipping, or cancelling an import
  does not allocate codes. Address-only imports create no policies or FC Codes.
- Existing policies keep their code through edits, F Code transfers, import
  updates, repeated commits, archiving, and restoration from the archive.
- Each workspace starts independently at `fc001`. Codes continue beyond three
  digits (`fc999` → `fc1000`). FC Code numbers are not reused after policies
  are deleted from that workspace. A failed transaction rolls its counter
  update back along with its policy changes.

## Existing policies and deployment

Migration **0007** assigns FC Codes to all existing active and archived policies.
Within each workspace, it orders policies by creation time and then policy number.
It preserves the 21 source fields, family assignments, metadata versions, business
timestamps, and history. Later policies continue after the assigned numbers.

Run the migration before starting the updated backend; deploy the frontend with
the updated backend. For a local environment configured through `.env`:

```sh
.venv/bin/alembic upgrade head
```

For production using the existing setup command:

```sh
.venv/bin/python -m app.deployment setup --env-file .env.production
```

The production `serve` command also applies migrations at startup. These changes
have been tested against disposable databases; they do not migrate your live
database until you run your deployment/migration process.

## API, storage, and recovery

Policy responses expose a top-level read-only `fc_code`. It is not part of
`values`, which remains the 21 original fields. Create requests, edits, and import
overrides cannot provide or replace it.

The database stores the code in `policy_metadata.fc_code` and the workspace's
last assigned number in `workspaces.last_fc_number`. A trigger increments the
counter atomically during insertion. Database constraints enforce a nonblank
code and uniqueness within the workspace; updates cannot change the code.
PDF values do not participate in the FC Code sequence.

Full database and scoped application backups include the codes and counters.
Legacy register CSV backups include FC Codes in metadata; restoring them preserves
those codes and advances the target counter past the restored codes. The CSV
format does not retain a historical counter higher than its remaining policies.
Older CSV archives from migrations 0003–0006 remain restorable and receive new
FC Codes during restoration. Older scoped archives from 0004–0006 remain checkable
and unpackable using their original columns. Scoped export still has no restore
API; its existing recovery procedure applies.
