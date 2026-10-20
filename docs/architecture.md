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
