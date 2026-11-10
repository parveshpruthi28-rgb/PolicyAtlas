"""Retain First Premium Receipt upload and import provenance."""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("uploaded_files", "imports"):
        op.drop_constraint(f"ck_{table}_document_type", table, type_="check")
        op.create_check_constraint(f"ck_{table}_document_type", table,
                                   "document_type IN ('nb_statement', 'commission_bill', 'policy_list', 'fpr')")


def downgrade():
    # The constraint rejects downgrading while FPR history still exists.
    for table in ("uploaded_files", "imports"):
        op.drop_constraint(f"ck_{table}_document_type", table, type_="check")
        op.create_check_constraint(f"ck_{table}_document_type", table,
                                   "document_type IN ('nb_statement', 'commission_bill', 'policy_list')")
