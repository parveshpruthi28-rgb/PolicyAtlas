# Backend flow

```mermaid
flowchart TD
    A[Authenticated upload of multiple PDFs] --> B[Bound request and file sizes]
    B --> C[Record uploaded_files history]
    C --> D{Existing content hash?}
    D -->|Yes| E[Link history to original import]
    D -->|No| F[Store original PDF]
    F --> G[Parse supported report with pdfplumber]
    G --> H[Check count and amount control totals]
    H --> I[Persist original import_rows and warnings]
    I --> J[Preview new rows and conflicts]
    J --> K[Explicit commit decisions]
    K --> L[Lock policy keys and check edit versions]
    L --> M[Atomic policy changes and audit history]
    M --> N[(All policy fields stored as TEXT)]
    G -->|Unsupported or unreadable| O[Failed upload history]
    H -->|Mismatch| O
```

```mermaid
erDiagram
    UPLOADED_FILES ||--o| IMPORTS : describes
    IMPORTS ||--o{ IMPORT_ROWS : stages
    IMPORTS o|--o{ POLICY_METADATA : last_applied
    POLICIES ||--|| POLICY_METADATA : policy_number
    POLICIES ||--o{ POLICY_CHANGES : policy_number
    IMPORTS o|--o{ POLICY_CHANGES : source
```

`DATABASE_URL` points to local PostgreSQL in development or Supabase PostgreSQL
in production. Storage follows `FILE_STORAGE`; authentication follows `AUTH_MODE`.
Production configuration validates these choices before the API starts.

Normal protected requests read account approval, the user's own workspace and its
membership role in one database SELECT. The result is reused only within that
request, with no cross-request permission cache. Pending, rejected and disabled
accounts remain blocked even if they still have membership or bootstrap allowlist
entries. Workspace headers cannot select another user's register; viewer roles
remain read-only. A missing membership follows the existing first-use provisioning
path and fresh approval/membership checks, without restoring revoked membership
in an existing workspace. Account/profile signup endpoints retain their separate
unapproved-user flow. This optimization needs no database migration.

The workspace cards use `GET /api/v1/overview` with optional `agent_code` or
`without_agent_code`. It returns only `records` (unarchived count), `all` (including
archives), `active` (unarchived Active business status), `due` (unarchived Active
or Lapsed policies due this calendar month in Asia/Kolkata), and `files` (all upload
history in the workspace, independent of agency). One narrow policy scan and one
upload count replace three paginated list requests and their family-head lookups.
The existing policy-status and invalid-date rules are reused; no policy values
are changed. Status calculation still scans candidate dates in Python. Deploy
the backend endpoint before the frontend that calls it; no migration is needed.
