# Add Policy controls

Open **Policies → Add policy**.

Use **FPR PDF** to autofill a new policy from a First Premium Receipt before
saving. Existing policies use the separate **Actions → Upload FPR** flow, which
fills only blank fields. See [FPR uploads](fpr-uploads.md) for supported fields,
FUP day calculation, agency code, premiums, and review rules.

**FC Code** is assigned automatically when saving and cannot be edited. It is
separate from **F Code**, which you enter to group family members. See
[FC Codes](fc-codes.md) for numbering, migration, and import behavior.

- **Payment mode** offers M, Q, H, Y, their MLY/QLY/HLY/YLY variants, SINGLE,
  and any other mode already saved in your register (including archived policies).
  The selected mode text is saved exactly, without converting existing aliases.
- **Agent code** lists all saved agency codes and always includes **Others**.
  The agency selected in the main page is prefilled. You can also choose no agent
  code. Leading zeros in codes are preserved.
- **Date of birth, commencement, FUP, and maturity** use native calendar inputs.
  The browser controls their display; saved values use **DD/MM/YYYY**. Dates can
  be left blank. Existing records retain their text-based editing controls so
  imported date text is preserved until explicitly changed.

## Reuse a family member's details

1. Enter the family's exact **F. code**. Matching is case-sensitive and preserves
   spaces, as in Family View. Suggestions include active policies across all
   agencies in your private register.
2. Open **Existing family member** and select the person to reuse. Options show
   their name, saved date of birth when present, and a reference policy number.
3. Review the copied **Policyholder, Date of birth, Mobile, Address, and Email**. Missing contact
   details become blank, so a previous selection's contacts are not retained.
4. Enter the new policy's remaining details and click **Create policy**.

Copied values are editable. Valid saved DOB values are populated in the calendar
and saved as DD/MM/YYYY. If a saved DOB cannot be recognized, the form asks you
to enter it manually. The source policy is not modified.

Identical name/date-of-birth/contact snapshots from multiple policies appear
once. Different contact details remain separate options with their reference
policy numbers, so the app does not silently merge conflicting contacts. For
large families, **Load more members** reveals subsequent suggestions.

Changing the F Code clears copied fields that have not been manually edited.
Manual edits are preserved. Choosing the manual-entry dropdown option keeps the
current form values for further editing. A new or unmatched F Code still allows
manual entry of a new member.

## API and deployment

- `GET /api/v1/payment-modes` returns distinct nonblank saved mode strings.
- `GET /api/v1/family-members?f_code=F001` returns matching active member/contact
  snapshots with `total`, `offset`, `limit`, and `items`. The default page size is
  50; `limit` accepts 1–200. All requests require normal workspace authentication.
- The existing `GET /api/v1/agent-codes` supplies agency choices.

Deploy the updated backend and frontend together. This feature adds read-only
lookup endpoints and form controls; it requires no new database migration.
