"""Manual business status overrides; other statuses are calculated on read."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("policy_metadata", sa.Column("manual_status", sa.Text(), nullable=True))
    op.create_check_constraint("ck_policy_manual_status", "policy_metadata",
                               "manual_status IS NULL OR manual_status IN ('surrender', 'death_claim')")


def downgrade():
    op.drop_constraint("ck_policy_manual_status", "policy_metadata", type_="check")
    op.drop_column("policy_metadata", "manual_status")
