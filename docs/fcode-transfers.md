# Transfer FC Code

Choose **Actions → Transfer FC Code** from the workspace header.

1. In **Transfer from**, use the single search field to find a policyholder name,
   policy number, FC Code, or phone number. All four accept partial text, ignoring case.
   Phone searches also ignore spaces, hyphens and parentheses.
   Every policy has an FC Code.
2. Select individual policies using their checkboxes. Searching a family does
   not select its members automatically. Selections remain across pages and
   searches, and can be removed in the **Selected policies** section. Up to
   500 policies can be transferred at once.
3. In **Transfer to**, either search existing policies and select one carrying
   the destination FC Code, or choose **Enter FC Code** and type a code manually.
   Existing and new codes are accepted; blank destinations are rejected. Codes use lowercase `fc` and at least three digits, for example `fc015`.
   The destination family's saved head stays selected. If no head has been saved,
   the policy selected in **Transfer to** is saved as the head, so it remains the
   head when transferred policies join instead of changing to **Not chosen**.
4. Click **Review transfer**, inspect every policy's current and destination
   code, then click **Transfer policies**. Nothing changes before that final step.

Only selected policies' FC Code changes. Unselected relatives stay in their
current families. Policies already carrying the destination code are unchanged.
Other source values and commission flags are preserved. Normal metadata versions
and update timestamps advance, and policy history records a `fc_code_transfer`
event with the before/after values and acting user. The destination record is
not edited merely because its code was selected. If needed, a separate family-head
choice is saved and recorded as a `choose_family_head` history event in the same
transaction. Manually entering an FC Code does not select a head.

Archived policies are excluded; restore one through normal policy controls
before transferring it. Existing-family selection validates the destination
policy too, so changing its code or archiving it after review blocks the transfer.

All selected policy versions and current FC Codes are checked before saving.
If any source or selected destination changed, no policies move. Refresh the
results and select them again. After a network interruption, check the current
family before retrying; the transfer may already have completed. Writes do not
automatically retry. Policy edits and imports continue to follow their existing
rules; uploads never overwrite FC Code or change FC family membership.

## API

Both endpoints require the normal approved-user bearer token.

`GET /api/v1/fc-code-transfers/candidates` accepts `search`, `offset`, and `limit`
(default 25, maximum 100). Search matches partial policyholder names, policy
numbers, FC Codes, or phone numbers, ignoring case and surrounding whitespace.
Phone matching also ignores spaces, hyphens and parentheses. Wildcard
characters are literal. The existing `name`, `policy_number`, and exact `fc_code`
filters remain available and combine with AND. Returns the usual
`{total, offset, limit, items}` policy page.

`POST /api/v1/fc-code-transfers` accepts:

```json
{
  "destination_fc_code": "fc002",
  "policies": [
    {"policy_number": "000123", "expected_version": 7, "expected_fc_code": "fc001"},
    {"policy_number": "000456", "expected_version": 3, "expected_fc_code": "fc003"}
  ],
  "destination_policy": {
    "policy_number": "000789", "expected_version": 9, "expected_fc_code": "fc002"
  }
}
```

Use real policy numbers and snapshot values. Omit `destination_policy` for a
manually entered destination. The response contains `destination_fc_code`,
`updated`, `unchanged`, and per-policy `from_fc_code`, `to_fc_code`, and new `version`.
Duplicates or invalid bodies return 422, missing policies 404, and stale/archived
selections 409. The transaction uses the same shared policy-write lock and sorted
per-policy locks as imports; table-wide policy deletion cannot interleave writes.

Migration **0009** is required. See [FC Codes](fc-codes.md) for migration and numbering.
Deploy backend and frontend together.

The legacy `/api/v1/fcode-transfers` API only edits imported source F Codes.
It no longer changes family membership and is not offered in the Actions menu.
