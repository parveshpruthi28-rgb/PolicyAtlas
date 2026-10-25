# Transfer F Code

Choose **Actions → Transfer F Code** from the workspace header.

1. In **Transfer from**, filter by policyholder name, policy number, or exact
   F Code. The name and number filters accept partial text. **Only policies
   without an F Code** finds empty and whitespace-only codes.
2. Select individual policies using their checkboxes. Searching a family does
   not select its members automatically. Selections remain across pages and
   searches, and can be removed in the **Selected policies** section. Up to
   500 policies can be transferred at once.
3. In **Transfer to**, either search existing policies and select one carrying
   the destination F Code, or choose **Enter F Code** and type a code manually.
   Existing and new codes are accepted; blank destinations are rejected. Codes
   retain their exact text, including leading zeros and case.
4. Click **Review transfer**, inspect every policy's current and destination
   code, then click **Transfer policies**. Nothing changes before that final step.

Only selected policies' F Code changes. Unselected relatives stay in their
current families. Policies already carrying the destination code are unchanged.
Other source values and commission flags are preserved. Normal metadata versions
and update timestamps advance, and policy history records a `fcode_transfer`
event with the before/after values and acting user. The destination record is
not changed merely because its code was selected.

Archived policies are excluded; restore one through normal policy controls
before transferring it. Existing-family selection validates the destination
policy too, so changing its code or archiving it after review blocks the transfer.

All selected policy versions and current F Codes are checked before saving.
If any source or selected destination changed, no policies move. Refresh the
results and select them again. After a network interruption, check the current
family before retrying; the transfer may already have completed. Writes do not
automatically retry. Policy edits and imports continue to follow their existing
rules; a transfer does not permanently lock F Code against future NB updates.

## API

Both endpoints require the normal approved-user bearer token.

`GET /api/v1/fcode-transfers/candidates` accepts `name`, `policy_number`, exact
`f_code`, `without_fcode`, `offset`, and `limit` (default 25, maximum 100).
Filters combine with AND; wildcard characters in name/number searches are
literal. Returns the usual `{total, offset, limit, items}` policy page.

`POST /api/v1/fcode-transfers` accepts:

```json
{
  "destination_f_code": "F002",
  "policies": [
    {"policy_number": "000123", "expected_version": 7, "expected_f_code": "F001"},
    {"policy_number": "000456", "expected_version": 3, "expected_f_code": ""}
  ],
  "destination_policy": {
    "policy_number": "000789", "expected_version": 9, "expected_f_code": "F002"
  }
}
```

Use real policy numbers and snapshot values. Omit `destination_policy` for a
manually entered destination. The response contains `destination_f_code`,
`updated`, `unchanged`, and per-policy `from_f_code`, `to_f_code`, and new `version`.
Duplicates or invalid bodies return 422, missing policies 404, and stale/archived
selections 409. The transaction uses the same shared policy-write lock and sorted
per-policy locks as imports; table-wide policy deletion cannot interleave writes.

No database migration, new table, dependency, or environment setting is needed.
Deploy backend and frontend together.
