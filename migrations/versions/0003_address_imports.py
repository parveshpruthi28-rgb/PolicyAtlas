"""Allow address-only Policy List import history."""
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('uploaded_files', 'imports'):
        op.drop_constraint(f'ck_{table}_document_type', table, type_='check')
        op.create_check_constraint(f'ck_{table}_document_type', table,
                                   "document_type IN ('nb_statement', 'commission_bill', 'policy_list')")


def downgrade():
    # Reject a downgrade while address imports exist, rather than losing history.
    for table in ('uploaded_files', 'imports'):
        op.drop_constraint(f'ck_{table}_document_type', table, type_='check')
        op.create_check_constraint(f'ck_{table}_document_type', table,
                                   "document_type IN ('nb_statement', 'commission_bill')")
