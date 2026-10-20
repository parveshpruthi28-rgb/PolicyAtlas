"""Text-only policies, upload history, staged imports, metadata and audit history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

POLICY_COLUMNS = (
    "f_code",
    "policy_holder",
    "date_of_birth",
    "commencement_date",
    "fup_date",
    "plan",
    "term",
    "ppt",
    "sum_assured",
    "base_premium",
    "total_premium",
    "mode",
    "nominee",
    "neft",
    "maturity_date",
    "agent_code",
    "address",
    "email",
    "mobile",
    "source_page",
)
TABLES = (
    "policies",
    "uploaded_files",
    "imports",
    "import_rows",
    "policy_metadata",
    "policy_changes",
)


def upgrade():
    op.create_table(
        "policies",
        sa.Column("policy_number", sa.Text(), primary_key=True),
        *(sa.Column(name, sa.Text(), nullable=False) for name in POLICY_COLUMNS),
    )
    op.create_table(
        "uploaded_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("original_filename", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.Text()),
        sa.Column("file_hash", sa.String(64)),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uploaded_by", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("duplicate_of_id", sa.String(36), sa.ForeignKey("uploaded_files.id")),
    )
    op.create_index("ix_uploaded_files_file_hash", "uploaded_files", ["file_hash"])
    op.create_table(
        "imports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "uploaded_file_id",
            sa.String(36),
            sa.ForeignKey("uploaded_files.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("parser_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("summary", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True)),
        sa.Column("committed_by", sa.Text()),
    )
    op.create_table(
        "import_rows",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("import_id", sa.String(36), sa.ForeignKey("imports.id"), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("policy_number", sa.Text(), nullable=False),
        sa.Column("values", JSONB(), nullable=False),
        sa.Column("warnings", JSONB(), nullable=False),
        sa.Column("errors", JSONB(), nullable=False),
    )
    op.create_index("ix_import_rows_policy_number", "import_rows", ["policy_number"])
    op.create_index(
        "ix_import_rows_import_row", "import_rows", ["import_id", "row_number"], unique=True
    )
    op.create_table(
        "policy_metadata",
        sa.Column(
            "policy_number", sa.Text(), sa.ForeignKey("policies.policy_number"), primary_key=True
        ),
        sa.Column("last_import_id", sa.String(36), sa.ForeignKey("imports.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "policy_changes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "policy_number", sa.Text(), sa.ForeignKey("policies.policy_number"), nullable=False
        ),
        sa.Column("import_id", sa.String(36), sa.ForeignKey("imports.id")),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("before", JSONB()),
        sa.Column("after", JSONB()),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_by", sa.Text(), nullable=False),
    )
    op.create_index("ix_policy_changes_policy_number", "policy_changes", ["policy_number"])
    # Block direct access through Supabase's browser-facing Data API. The backend
    # uses a trusted owner/BYPASSRLS role and enforces its two-user allowlist.
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade():
    for table in reversed(TABLES):
        op.drop_table(table)
