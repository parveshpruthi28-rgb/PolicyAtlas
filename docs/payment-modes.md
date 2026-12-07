# Payment modes

Policy forms offer M, Q, H, Y and SINGLE (plus blank for missing data).
Recognized labels are normalized consistently on creation, editing, Excel,
NB and FPR imports: MLY/Monthly → M, QLY/Quarterly → Q, HLY/Half-yearly/
Semi-annual → H, YLY/Yearly/Annual → Y, S/SP/Single premium → SINGLE.
Matching ignores case, whitespace, periods, underscores and hyphens. Unknown
import values are left blank with a review warning; they never overwrite a saved
mode through the normal blank-field import merge rules. Numeric FPR modes retain
the existing requirement for supporting commencement/next-due interval evidence.

Migration 0016 normalizes existing active and archived policies across workspaces.
Unknown saved modes become blank. Changed values retain before/after snapshots in
policy change history under payment_mode_normalize, and policy versions advance
so stale reviews cannot overwrite the conversion. No source PDFs, historical
import rows or existing history entries are rewritten. Deploy the backend with
its normal migration runner before deploying the updated form.
