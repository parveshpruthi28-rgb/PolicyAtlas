# Excel policy import

Use **Actions → Upload Excel policy list (.xlsx)**. Select the workbook, upload,
then review the extracted policies. Summary buttons filter New, Changes, Invalid,
and other results. Apply/Skip choices stay selected across filters and pages.
Nothing changes in the register until **Confirm import → Save to policy register**.

## Supported workbook

Use an `.xlsx` Policy List export with one visible policy-data worksheet.
The importer finds its headers within the first 20 rows, ignores report titles,
blank rows, and the Total Policies footer. It matches columns by heading rather
than position. A workbook with multiple matching policy worksheets is rejected
rather than choosing one silently. `.xls`, `.xlsm`, encrypted workbooks, formula
cells in imported columns, and spreadsheet error/boolean cells are unsupported;
replace those cells with plain values before importing.

Excel uploads accept **one file at a time, at most 2500 policy rows and 2 MiB
per file**. Split larger workbooks into separate files of up to 2500 policies,
keeping the column headers in each. Upload, review, and save one file before
starting the next. A smaller configured MAX_POLICY_ROWS still applies.
Oversized workbooks are rejected as a whole; rows are never silently truncated.
Old pending Excel reviews above 2500 rows cannot be saved: discard them and
upload smaller files. Previously committed imports remain unchanged.

These limits bound parsing, preview, and background save work. The importer
also limits expanded ZIP contents to 16 MiB and checks worksheet row/cell limits
while parsing, before building a full oversized worksheet tree. Excel validation
runs before original-file storage; rejected workbooks retain failed upload history
without storing a new original or creating an import. It does not execute formulas or load external resources.

| Spreadsheet heading | Policy field |
| --- | --- |
| Policy Number | Policy number, used to match existing policies |
| Policy Holder | Policyholder |
| DOB | Date of birth |
| Mobile, Email, Address | Matching contact fields |
| Agency Code | Agent code |
| Commecement Date / Commencement Date | Commencement date |
| Plan, Term, PPT, Sum Assured | Matching policy fields |
| Mode | Payment mode |
| FUP Date | FUP date |
| Premium | Both base premium and total premium |
| Nominee | Nominee |
| Maturity Date (optional) | Maturity date |
| NEFT | NEFT, retained as source text |
| SNo, Family Code, F Code, FC Code | Ignored |

### Smart header recognition

Standard Policy List exports and abbreviated policy-data exports use the same
upload action. Column order, capitalization, spaces, and punctuation do not
matter. The importer recognizes these additional exact aliases automatically:

| Export heading | Policy field |
| --- | --- |
| PolNum | Policy number |
| CName | Policyholder |
| DOC | Commencement date |
| DOM | Maturity date |
| FUP | FUP date |
| SA | Sum assured |
| Prem | Both base premium and total premium |
| Nom | Nominee |
| Agent | Agent code |
| Mob | Mobile |
| Mail | Email |
| Add1, Add2, Add3, PIN | Combined postal address, in that order |

Plan, Term, PPT, Mode, DOB, and NEFT are also recognized in abbreviated exports.
Empty address components are omitted; a populated Address column takes priority
over the split components. Component source values remain in review provenance.
Policy numbers, agent codes, mobile numbers, and PINs retain text leading zeros.

Only recognized fields are imported. Internal IDs, PolCode, FamCode, Status,
FullStatus, FullName, PolDOB, PreTax, PremiumFull, FupNew, FupOld, and other
unrecognized columns are ignored. Prem and FUP are the source columns used for
premium and FUP; the importer does not infer values from similarly named columns.
Multiple headings for the same field (for example, Premium and Prem) are rejected
as ambiguous. Formulas in ignored data columns are not imported or executed;
formulas in recognized columns still require replacement with plain values.

Wide exports may retain extra columns. The **2500-policy and 2 MiB limits still
apply**: split larger exports into separate workbooks with the same headers and
one visible policy worksheet, then upload and save each part in turn.
Smart recognition uses parser version `policy-xlsx-v2` and needs no database
migration. Re-upload an older or rejected workbook to create a preview with the
current recognition rules; saved policies only change when an import is confirmed.

Each new policy receives an automatically allocated FC Code. Existing FC
assignments and family heads are preserved. Excel does not create, update, or
transfer imported F Codes. Use **Transfer FC Code** for family membership.

Text identifiers and leading zeros are preserved. Integer numeric identifiers
are converted to plain text; supported zero-padding formats are respected.
Excel may already have lost leading zeros or precision before export; the app
does not invent missing digits. Store identifiers as text in Excel when unsure.

DOB and other dates support DD-MM-YYYY, DD/MM/YYYY, ISO dates, and native Excel
serial dates (1900/1904 calendars). Saved valid dates use DD/MM/YYYY. Invalid
or placeholder dates become blank with review notes and the original value is
retained in source details. Blank values do not overwrite saved fields.
Payment modes M/Q/H/Y and their existing aliases are accepted. S and Single
Premium map to SINGLE; full names such as Monthly and Half-Yearly are recognized.
Missing or unknown modes stay blank with review notes.

## Database writes

Saving writes policy records, metadata, and audit history in groups of up to
100 policies. All groups remain in one transaction: any failure rolls back
the entire import, including FC Code allocation. Retrying a completed import
returns its existing result without duplicating records. The 2,500-policy
file limit still applies. Extraction and preview use synchronous requests.
Final confirmation starts a persistent background save, with progress and an
approximate time remaining. Closing the window does not cancel it. Unfinished
saves are recovered after a backend restart. See [save progress](import-progress.md).

## Update and review rules

- Same policy-number matching, version checks, blank-value preservation,
  conflict detection, and atomic commit behavior as NB statements.
- Both premiums update from Premium when writable. Commission-created/updated
  policies retain their commission-protected fields: policyholder, plan, PPT,
  FUP, commencement date, base premium, and total premium, including saved blanks.
  Other Excel fields can update normally. Existing commission flags are retained.
- Missing policy numbers and invalid identifiers are marked Invalid and skipped
  by default in the UI. Correct the workbook and upload again to fix them.
  Duplicate policy numbers require explicit selection of at most one row.
- Archived policies are skipped unless separately restored through policy controls.
- Review details show worksheet name and original Excel row number. Invalid
  dates, missing names, and unsupported modes generate notes for review.
- Original XLSX bytes, file history, import rows, and audit history are retained.
  Re-uploading unchanged content reuses its pending or committed import, just as
  NB uploads do. Discard an import to start a fresh review from the same workbook.

**Uploaded files → Document type → Excel policy list** finds these uploads.
Downloads retain XLSX format. **Delete all uploaded files** also removes tracked
XLSX originals and their import history while keeping saved policies.

## API and deployment

`POST /api/v1/xlsx-imports` accepts multipart `files`; review/commit/discard use
the existing `/api/v1/imports` endpoints. `document_type=xlsx` filters file history.
Normal workspace authentication and write permissions apply.

Deploy frontend and backend together. Migration **0010** allows the new document
type in upload/import history; no source-policy columns change. Apply it using
`.venv/bin/alembic upgrade head` in the configured environment.

For production Supabase Storage, run the existing setup command before using
Excel uploads:

```sh
.venv/bin/python -m app.deployment setup --env-file .env.production
```

Setup applies migrations and adds the XLSX MIME type to an existing private
PDF bucket's allowlist, preserving its other permitted MIME types. New buckets
allow both PDFs and XLSX. The allowlist uses the [Supabase Storage bucket update API](https://supabase.com/docs/reference/python/storage-updatebucket). No live setup, migration, or data import is performed
by development tests.

Full/scoped application backups include Excel import history automatically.
Register CSV backups preserve the imported policy records and FC assignments;
restoration accepts the older supported schema versions too. Original XLSX
files follow the same separate file-storage recovery process as PDFs.
