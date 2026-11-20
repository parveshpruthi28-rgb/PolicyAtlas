"""Track verified daily register backups per workspace."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "register_backup_states",
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("drive_file_id", sa.Text()),
    )
    op.execute('ALTER TABLE "register_backup_states" ENABLE ROW LEVEL SECURITY')


def downgrade():
    op.drop_table("register_backup_states")
