# FC Codes and families

**FC Code** (`FC001`, `FC002`, …) is the application's family code. Policies
sharing an FC Code belong to the same family, even when they have different
imported F Codes. **Imported F Code** remains the original document field for
reference and search; changing it does not change family membership.

## Everyday use

- Every newly created or imported policy starts with a fresh FC Code, unless
  **Add Policy** explicitly selects an existing active family's FC Code.
- In **Add Policy**, leave FC Code blank for a new family. Enter an existing
  FC Code to join that family and select an existing member to copy their name,
  DOB, mobile, address, and email. Review those values before saving.
- **Actions → Transfer FC Code** moves selected policies into another family.
  Select a destination policy, or enter a code such as `FC015` manually. An
  unused code starts a new family. Review and confirm before anything changes.
  Unselected policies stay in their current families. Up to 500 policies can move
  in one atomic transfer; archived policies must be restored first.
- Family View, Choose Family Head, the Due List's family view and family PDF,
  member suggestions, and policy-deposit details all use FC Code.
- The register and date views have an FC Code column. Register, family, and
  date-view search can find it; Due List PDF column choices include it.
- Normal policy editing shows FC Code read-only. Use the transfer action to
  change it. Each changed policy gets a new version and an `fc_code_transfer`
  audit entry; its imported values and commission flags are preserved.
- Moving a chosen head clears its former family-head choice. Moving a member
  does not clear the remaining family's head. A moved member acquires its new
  family's chosen head automatically. Archiving a head also clears its choice.
- Upload updates never overwrite FC Code or change family membership, including
  when the PDF's F Code matches another family's code.

## Numbering and migration

Migration **0012** converts existing FC Code prefixes to uppercase (`FC001`),
including the keys of saved family-head choices. Numbers, family memberships,
head selections, metadata versions/timestamps and allocation counters are
preserved. New allocations and backups use uppercase. Lowercase API inputs are
accepted and normalized for older clients; imported F Codes keep their original
text and case. Historical audit snapshots retain their original spelling.

A family with one unarchived policy automatically displays that policy as its
head, using its current name, address and mobile. This default is calculated
across all agencies, independently of filters. Multi-policy families use an
explicit head choice; see [Family heads](family-heads.md).

Each workspace has its own sequence. Codes grow beyond three digits
(`FC999` → `FC1000`). Automatic allocation and manual assignments advance the
workspace counter atomically; deleted or merged-away numbers are not automatically
reused. Assigning `FC900` manually means the next automatic code is at least
`FC901`. Failed transactions roll back both assignments and counters.
**Actions → Delete all policies…** clears the entire register and resets its FC
counter in the same transaction. New policies, including ordinary PDF or Excel
reuploads, then start again at `FC001`. Archiving individual policies or deleting
uploaded files alone keeps the counter. Other workspaces are unaffected.
Register backup restores select **Restart FC Codes from FC001** by default. This renumbers
families and resets the counter while preserving membership and chosen heads;
clear the option to preserve saved codes. See [ZIP restore](daily-register-backups.md#restore-a-register).

Migration **0009** changes FC Code from a unique policy reference to a shared
family code. Existing policies with the same exact nonblank imported F Code
receive the lowest FC Code already assigned within that family. Blank or
whitespace-only F Codes remain separate families. Case and trailing spaces in
existing F Codes remain significant during this one-time conversion. Archived
members are included, existing family-head selections are moved to the new FC
Code, and source values, versions, and timestamps are preserved. The counter is
not reduced, so retired codes are not automatically reassigned.

Deploy backend and frontend together and apply the migration:

```sh
.venv/bin/alembic upgrade head
```

For production using the project's environment setup:

```sh
.venv/bin/python -m app.deployment setup --env-file .env.production
```

The production `serve` command also applies migrations at startup. Automatic
migration downgrade is refused because shared family codes cannot be converted
back to unique policy references safely; recovery uses a pre-migration database
backup. Development and test verification does not migrate the live database.

## API and storage

- `POST /api/v1/policies` optionally accepts top-level `fc_code` for an existing
  active family in the current workspace. Omit it to allocate a new family.
- `GET /api/v1/family-members?fc_code=FC001` lists active member suggestions.
- `GET /api/v1/family-heads/candidates?fc_code=FC001` searches families.
  Choosing a head requires `expected_fc_code`, policy version, and head revision.
- `GET /api/v1/fc-code-transfers/candidates` filters by `name`, `policy_number`,
  or exact `fc_code`, with normal pagination.
- `POST /api/v1/fc-code-transfers` accepts `destination_fc_code`, `policies`
  (each with `policy_number`, `expected_version`, `expected_fc_code`), and an
  optional `destination_policy` with the same snapshot fields. Stale, archived,
  missing, duplicate, invalid, or unauthorized selections reject the whole
  transfer. All endpoints use normal workspace authorization; viewers cannot write.

FC Code remains top-level in policy responses and is stored in
`policy_metadata.fc_code`, separate from the 21 imported `values` fields.
`workspaces.last_fc_number` holds the allocation counter. A nonunique index
supports family lookup. For backup column compatibility, `family_heads.f_code`
and its hashed key now store the selected family's FC Code.

Full database and scoped application backups include assignments, heads, and
counters. Legacy register CSV backups preserve shared FC assignments; restoring
older CSV archives converts matching imported F Codes into shared FC families.
The CSV format does not retain family-head choices or a historical counter
higher than its remaining policies. Older scoped archives remain checkable and
unpackable in their original layout; scoped export still has no restore API.
