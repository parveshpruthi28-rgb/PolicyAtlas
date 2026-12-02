"""User profiles and administrator approval for verified signups."""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("email", "full_name", "mobile", "agency_name"):
        op.add_column("user_profiles", sa.Column(name, sa.Text(), nullable=False, server_default=""))
    op.add_column("user_profiles", sa.Column("date_of_birth", sa.Date()))
    op.add_column("user_profiles", sa.Column("status", sa.Text(), nullable=False, server_default="pending"))
    op.add_column("user_profiles", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("user_profiles", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")))
    op.add_column("user_profiles", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    op.add_column("user_profiles", sa.Column("reviewed_by", sa.Text()))
    # Every pre-registration profile belonged to an already approved account.
    op.execute("UPDATE user_profiles SET status = 'active', updated_at = created_at")
    op.create_check_constraint("ck_user_profile_status", "user_profiles", "status IN ('pending', 'active', 'rejected', 'disabled')")
    op.create_index("ix_user_profiles_status_created", "user_profiles", ["status", "created_at"])


def downgrade():
    raise RuntimeError("Restore a pre-registration database backup to remove account approval history")
