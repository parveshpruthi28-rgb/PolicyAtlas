# Choose Family Head

Use **Actions → Choose Family Head**. Use the single search field for policyholder
name, policy number, FC Code, or phone number (all or part of the saved text,
ignoring case). Phone searches also ignore spaces, hyphens and parentheses.
Results expand to all active policies in each matching
family, across agencies in your private workspace.

Select one policy's radio button, check the displayed Head/Member roles, and click
**Save family head**. Saving replaces that family's previous head. Each exact,
FC Code has at most one head; different workspaces keep independent choices.
Every policy has an FC Code; use Transfer FC Code to join policies into a family.

A family with exactly **one unarchived policy** automatically uses that policy
as its head. This rule counts the whole family across all agencies, independently
of the current search, agency, date range, or page. An archived policy is never
chosen automatically. Existing explicit head choices take priority.

The automatic default is calculated from current membership, with `automatic=true`
and a null revision; it does not write a choice or audit entry while browsing.
When **Transfer FC Code → Transfer to** selects an existing policy, that destination
is saved as the head if the family has no explicit choice. Its head role therefore
remains when transferred members join. For other ways of adding members, use
Choose Family Head if needed. A saved explicit choice remains selected as
members join. If archiving or transferring a chosen head leaves one unarchived
policy behind, that remaining policy becomes the automatic default.

The choice is anchored to the selected **policy number**, since there is no separate
person ID in the register. If someone holds several policies, choose one as the
head record; other policies remain members. The Family View still groups that
person's policies together by their existing name/date-of-birth grouping.

- The policy register has a visible **Family role** column: Head, Member,
  or Not chosen. It can be hidden with Columns.
- Family View shows the head's name, address and mobile in the centered family
  header, using the selected head policy's current contact values, including when
  that policy is outside the selected agency. Blank contacts show placeholders;
  another member's details are never substituted. The family premium total is
  at the bottom right of the card. The head's policies
  group first, with the selected policy first inside that group.
- Due List's family view and its family PDF use the head's name in the header
  and put the selected policy first when it matches the current filters.
  A head who is outside the due period or agency filter is shown by name only;
  the displayed rows, counts, and premium totals still include only matching policies.
- Editing the selected policy's name updates the displayed head name. Moving its
  FC Code through a manual transfer or archiving it clears the old choice.
  Moving/restoring it later does not automatically choose it again.
- Other policies added or moved into a family automatically display as members
  when that family already has a head.

Multi-policy families without an explicit choice remain **Not chosen**. This action
does not edit FC Codes, premiums, dates, or imported source fields. Choices are stored
in `family_heads`, and included in full database and scoped workspace/user backups.
Older backups do not contain choices made after their creation. Legacy register CSV
backups do not include family-head choices. The in-app policy-register ZIP includes
explicit choices in `families.csv`. Automatic singleton heads are recomputed after
restore from the restored policies and FC assignments.

## Deploy

Run the normal database migration before starting the updated backend:

```sh
.venv/bin/alembic upgrade head
```

Migration `0005` creates `family_heads`; migration `0009` converts existing choices to shared FC Codes.
Migration **0012** converts stored FC Codes and family-head keys to uppercase,
preserving assignments, chosen policy numbers, revisions, versions, counters and
timestamps. Deploy both components with this migration before using the new UI.
Deploy both the backend and frontend. Deployments already running `alembic upgrade
head` as their release/start step will apply it automatically.

## API

- `GET /api/v1/family-heads/candidates?search=...`
  returns complete active families, paginated by family (`offset`, `limit` 1–50).
  Search matches names, policy numbers, FC Codes or phone numbers. The existing
  `name`, `policy_number` and `fc_code` parameters remain available and combine
  with AND. Wildcard characters are literal.
- `POST /api/v1/family-heads` accepts `policy_number`, `expected_version`,
  `expected_fc_code`, and `expected_head_revision` (null for an unchosen family,
  otherwise the revision from its `family_head`). It returns the chosen head.

Normal workspace authentication applies. Viewers can read but cannot save. Stale
policy or family-head snapshots return 409: refresh the family and choose again.
Choices record who saved them and when, and add a `choose_family_head` policy
history entry. Changes to a different family are independent.

Head responses include `policy_number`, `name`, `address`, `mobile`, `revision`
and `automatic`. An automatic head has `revision=null`; an explicit head has its
stored revision. `expected_head_revision=null` is valid when explicitly selecting
a head for a currently automatic family.
