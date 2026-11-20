# Add Policy controls

Open **Policies → Add policy**.

Use **FPR PDF** to autofill a new policy from a First Premium Receipt before
saving. Existing policies use the separate **Actions → Upload FPR** flow, which
fills only blank fields. See [FPR uploads](fpr-uploads.md) for supported fields,
FUP day calculation, agency code, premiums, and review rules.

**FC Code** groups policies into families. Leave it blank to allocate a new
family when saving, or enter an existing FC Code to join that family. Saved
policies move through **Actions → Transfer FC Code**. **Imported F Code** is
retained separately as document data. See [FC Codes](fc-codes.md).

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

1. Enter the family's exact **FC Code**, such as `FC001`. Suggestions include active policies across all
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

Changing the FC Code clears copied fields that have not been manually edited.
Manual edits are preserved. Choosing the manual-entry dropdown option keeps the
current form values for further editing. You can enter a new member manually in an existing family. For a new family,
leave FC Code blank; an unmatched code is rejected.

## API and deployment

- `GET /api/v1/payment-modes` returns distinct nonblank saved mode strings.
- `GET /api/v1/family-members?fc_code=FC001` returns matching active member/contact
  snapshots with `total`, `offset`, `limit`, and `items`. The default page size is
  50; `limit` accepts 1–200. All requests require normal workspace authentication.
- The existing `GET /api/v1/agent-codes` supplies agency choices.

Deploy the updated backend and frontend together. Apply migration **0009** for FC family grouping; see [FC Codes](fc-codes.md).
