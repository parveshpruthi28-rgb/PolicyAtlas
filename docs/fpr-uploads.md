# First Premium Receipt uploads

## New policy

Open **Policies → Add policy → Upload receipt** and choose one First Premium Receipt.
The supported format is the single-page LIC NAV-ANANDA receipt with labelled
tables. Review the populated form, complete any missing details, and select
**Create policy**. Uploading alone creates no policy.

Only empty form fields are populated; typed values are kept. The receipt policy
number must match an already-entered number. While linked, the number is read-only.
**Remove FPR link** keeps the form values and permits ordinary manual creation.
An existing policy number is refused here: use the existing-policy action below.
The new policy receives the normal automatic FC Code.

## Existing policies

Use **Actions → Upload FPR · fill missing details**, choose up to ten PDFs, and
review each receipt before confirmation. Matching uses the exact policy number
across all agencies within your private workspace. This action never creates a
policy; unmatched policies are skipped. Archived policies cannot be updated.

FUP fills an empty date or updates when the receipt date is strictly later than
the saved register date. Equal, earlier, blank, or invalid receipt dates do not
replace a saved FUP. A nonblank invalid saved FUP is kept for manual correction.
All other fields fill only empty or whitespace-only values; nonblank values,
including `0`, `N/A`, and existing date text, are kept. Every save rechecks the current
record and requires the reviewed version for changes; stale reviews must refresh.
F Code, FC Code, manual status, and commission-source flags stay unchanged.

## Field mapping

| Receipt field | Application field |
| --- | --- |
| Policy Number | Policy number (match key) |
| Name | Policyholder, for new-policy form autofill only |
| Life Assured DOB | Date of birth; proposer DOB is not used |
| Date of Commencement / Date of Risk | Commencement date (DOC) |
| Policy Term / Prem. Paying Term | Term / premium-paying term |
| Sum Assured | Sum assured; supplementary rider sums are not added |
| Next Premium Due | FUP date |
| Mode of Prem. / Mode of Premium. | Payment mode |
| Nominee 1–4 names | Nonblank names joined with semicolons |
| Proposer Address and Pin Code | Address, including the printed PIN |
| Mobile No., if present | Mobile |
| Date of Maturity | Maturity date |
| AGENCY CODE | Agent code, preserving leading zeros and suffixes; Supervisor Code is ignored |
| Installment Prem. / Installment Premium. | Base premium and total premium, copied without numeric coercion |

Receipt totals, GST, rider sums, plan descriptions, and supervisor codes do not
replace installment premium, plan, sum assured, or agency code.

Full dates are normalized from recognized source formats to **DD/MM/YYYY**.
When Next Premium Due contains only month/year, its day comes from the
**receipt's DOC**: DOC `15/05/2026` with `11/2026` becomes `15/11/2026`.
A printed full FUP date keeps its own day. An absent/invalid DOC or an impossible
day (such as 31 February) leaves FUP blank with a review note; days are not clamped.
The original month/year remains visible in the form/review notes and receipt.
An existing valid FUP advances only to a strictly later valid receipt date.

Numeric payment modes 1/3/6/12 are mapped to M/Q/H/Y only when the receipt's DOC
and next-due month confirm that interval. Full names map to register codes:
Monthly → M, Quarterly → Q, Half Yearly/Half-Yearly/Semi-Annual → H,
Yearly/Annual/Annually → Y, and Single Premium → SINGLE. Existing recognized
abbreviations remain supported. Ambiguous labels such as Bi Monthly remain
blank for manual selection. Review notes identify the
mapping. A missing mobile number never erases an entered/saved number.

## History, API, and deployment

Original PDFs and their upload history are retained. **Uploaded files → Document
type → First Premium Receipt** finds them. Creation/update history links the FPR
source. Failed or cancelled uploads do not save policy changes. Repeated commits
are idempotent. Re-uploading a completed receipt creates a fresh review against
the current register.

- `POST /api/v1/fpr-imports`: normal authenticated multipart `files` upload;
  one receipt/policy per PDF. Existing upload limits and workspace permissions apply.
- Existing-policy review/commit/discard use the shared `/api/v1/imports/{id}` routes.
  FPR commits reject field overrides and cannot create policies.
- New-policy form saves use `POST /api/v1/policies` with the reviewed form values
  and optional `fpr_import_id`. The import must be an available FPR in the same
  workspace, with the same policy number. Creation and receipt bookkeeping are
  committed together.

Migration **0008** adds `fpr` to the permitted document types; it does not change
policy values or existing FC Codes. Apply it before using the updated backend
and frontend. Local configuration through `.env`:

```sh
.venv/bin/alembic upgrade head
```

For production, use the existing deployment setup/startup process; for example:

```sh
.venv/bin/python -m app.deployment setup --env-file .env.production
```

Full/scoped application backups include FPR import history. Original PDF bytes
follow the existing separate file-storage recovery process. Legacy register
archives from schema 0003–0007 remain accepted for restoration into an empty
register; their historical data is not rewritten.


After updating from an older FPR parser, re-upload the PDF to extract a fresh
review using the updated field recognition. Old previews and committed receipts
remain unchanged for history. Existing nonblank saved payment modes are still
preserved by the blank-only update rule.

Parser v4 supports both the original grid receipts and text-based NAV-ANANDA rounded-card/borderless layouts. It fills missing table fields using labelled text and positions, uses the Life Assured section for DOB and the Proposer Address block for address, and never substitutes supervisor or branch details. Scanned/image-only receipts still require OCR; missing or ambiguous values remain blank for review. Plan descriptions are not converted into numeric plan codes.
