# Address updates from Policy Lists

Choose **Actions → Update addresses**, upload a digital BLISS **Policy Statement /
Policy List** PDF in the supported sample layout, then select **Review address
updates**. Compare **Current address** and **New address**, choose Apply/Skip,
and confirm. Nothing changes on upload alone. The shared agency selector does
not restrict this action: policy numbers are matched exactly across all agencies.

Only the existing `policies.address` value can change. No new policy is ever
created; no archive is restored; names, phones, emails, F Codes, agent codes,
policy dates, premiums, and commission flags remain unchanged. Successful changes
increment the policy version and create `address_update` audit entries. The normal
system update timestamp and last-import link also update.

The parser validates the page size, fixed table header positions, row borders,
serial sequence, first-page count, and final policy count. The template's bold
name and reserved mobile line are excluded; postal address lines are joined with
spaces. Email blocks and trailing phone-like contact values are excluded. Six-digit
postal codes and policy-number leading zeros are preserved. Scans, NB statements,
commission bills, and different layouts are rejected. Inspect the preview carefully,
especially records whose original contact/address text is incomplete or malformed.

- Unmatched policy numbers, masked/invalid numbers, blank addresses, and archived
  policies are skipped automatically, even if an API caller attempts Apply.
- Blank source addresses never erase a saved address.
- Identical addresses are unchanged without a version increment or extra audit.
- Identical repeated source rows collapse into one candidate, retaining source
  page/serial details. Different addresses for the same policy remain separate
  conflict rows: apply at most one and skip the rest. Applying multiple candidates
  returns 409 without partial changes.
- Updates require an explicit Apply with the current policy version. A stale
  review returns 409; refresh and review again. Pending imports that propose a
  different address are included in conflict checks.
- Existing bulk-discard, file history, original PDF download, authenticated access,
  and backend file cleanup also work for this document type.

## API

1. `POST /api/v1/address-imports`: multipart `files`, using the normal PDF batch,
   file-size, page-count, and row-count limits. Existing bearer authentication.
2. `GET /api/v1/imports/{id}?limit=500&offset=0`: shared preview, with
   `document_type: "policy_list"`. Rows include `current_address` and extracted
   `values.address`; source page/serial information is in
   `source_details.address_sources`. Skipped rows have explanatory warnings.
3. `POST /api/v1/imports/{id}/commit`:

```json
{
  "decisions": [
    {"row_id": "ACTUAL_ROW_ID_FROM_PREVIEW", "action": "apply", "expected_version": 3},
    {"row_id": "ANOTHER_ACTUAL_ROW_ID", "action": "skip"}
  ]
}
```

Overrides are rejected for address imports. Unmatched/blank/archived/invalid rows
are still skipped if the caller sends no decisions. Updates are rechecked under
policy locks, and the entire commit succeeds or rolls back together. `inserted`
is always zero. Repeating a committed request returns the saved receipt.

`GET /api/v1/uploaded-files?document_type=policy_list` lists these uploads.
A repeated upload reuses a current pending preview. After commit or discard,
re-uploading creates a fresh review against the current register while reusing
the stored PDF. This lets policies added later receive an address on a subsequent
review. It does not replay an old commit automatically.

## Deployment

The address parser releases each page's pdfplumber layout, character, geometry,
and text-map caches as soon as the page is processed, including on rejection.
The first/last pages used to check totals are also released immediately. Only
extracted text and provenance are retained for review. This limits retained page
data for long reports; simultaneous imports and live-server overhead still add
to overall memory use. This optimization does not change extracted results or
require a new parser version, migration, or environment setting. NB and commission
parsers now use the same page-cache cleanup, including commission header crops.

Deploy backend and frontend together. Migration **0003** expands the document-type
constraints on uploads/imports; it does not change the policy table or existing
policy values. Locally run `.venv/bin/alembic upgrade head` before starting the
backend. The existing Render backend start command applies migrations on deploy.
No new dependencies, environment variables, or storage bucket are required.

Tests use synthetic PDF records. To also verify the private sample, set
`POLICY_LIST_SAMPLE_PDF` to its local path when running `scripts/run_tests.py`.
No private PDF or extracted contact data is committed to the repository.
