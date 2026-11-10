# Choose Family Head

Use **Actions → Choose Family Head**. Search by policyholder name, policy number,
or FC Code (all or part of the saved text). Combining filters requires the same
policy to match them. Results expand to all active policies in each matching
family, across agencies in your private workspace.

Select one policy's radio button, check the displayed Head/Member roles, and click
**Save family head**. Saving replaces that family's previous head. Each exact,
FC Code has at most one head; different workspaces keep independent choices.
Every policy has an FC Code; use Transfer FC Code to join policies into a family.

The choice is anchored to the selected **policy number**, since there is no separate
person ID in the register. If someone holds several policies, choose one as the
head record; other policies remain members. The Family View still groups that
person's policies together by their existing name/date-of-birth grouping.

- The policy register has a visible **Family role** column: Head, Member,
  or Not chosen. It can be hidden with Columns.
- Family View shows the head's name in the family header and the head's policies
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

Existing families remain **Not chosen** until someone makes a choice. This action
does not edit FC Codes, premiums, dates, or imported source fields. Choices are stored
in `family_heads`, and included in full database and scoped workspace/user backups.
Older backups do not contain choices made after their creation. Legacy register CSV
backups do not include family-head choices.

## Deploy

Run the normal database migration before starting the updated backend:

```sh
.venv/bin/alembic upgrade head
```

Migration `0005` creates `family_heads`; migration `0009` converts existing choices to shared FC Codes.
Deploy both the backend and frontend. Deployments already running `alembic upgrade
head` as their release/start step will apply it automatically.

## API

- `GET /api/v1/family-heads/candidates?name=...&policy_number=...&fc_code=...`
  returns complete active families, paginated by family (`offset`, `limit` 1–50).
- `POST /api/v1/family-heads` accepts `policy_number`, `expected_version`,
  `expected_fc_code`, and `expected_head_revision` (null for an unchosen family,
  otherwise the revision from its `family_head`). It returns the chosen head.

Normal workspace authentication applies. Viewers can read but cannot save. Stale
policy or family-head snapshots return 409: refresh the family and choose again.
Choices record who saved them and when, and add a `choose_family_head` policy
history entry. Changes to a different family are independent.
