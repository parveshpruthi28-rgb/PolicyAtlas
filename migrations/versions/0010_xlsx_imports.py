"""Retain reviewed XLSX policy imports alongside PDF imports."""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def checks(types):
    for table in ("uploaded_files", "imports"):
        name = f"ck_{table}_document_type"
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"document_type IN ({types})")


def upgrade():
    checks("'nb_statement', 'commission_bill', 'policy_list', 'fpr', 'xlsx'")


def downgrade():
    checks("'nb_statement', 'commission_bill', 'policy_list', 'fpr'")
