"""Commission document types, grouped-row provenance, and persistent policy flags."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("uploaded_files", "imports"):
        op.add_column(table, sa.Column("document_type", sa.Text(), nullable=False, server_default="nb_statement"))
        op.create_check_constraint(
            f"ck_{table}_document_type", table,
            "document_type IN ('nb_statement', 'commission_bill')",
        )
    op.add_column("import_rows", sa.Column("source_details", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    for name in ("created_from_commission_bill", "updated_from_commission_bill"):
        op.add_column("policy_metadata", sa.Column(name, sa.Text(), nullable=False, server_default="no"))
        op.create_check_constraint(f"ck_policy_metadata_{name}", "policy_metadata", f"{name} IN ('yes', 'no')")


def downgrade():
    for name in ("created_from_commission_bill", "updated_from_commission_bill"):
        op.drop_constraint(f"ck_policy_metadata_{name}", "policy_metadata", type_="check")
        op.drop_column("policy_metadata", name)
    op.drop_column("import_rows", "source_details")
    for table in ("uploaded_files", "imports"):
        op.drop_constraint(f"ck_{table}_document_type", table, type_="check")
        op.drop_column(table, "document_type")
