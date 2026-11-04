"""One selected family head per workspace and exact F Code."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "family_heads",
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"),
                  primary_key=True, server_default="00000000-0000-0000-0000-000000000001"),
        sa.Column("f_code_key", sa.String(64), primary_key=True),
        sa.Column("f_code", sa.Text(), nullable=False),
        sa.Column("policy_number", sa.Text(), nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column("chosen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("chosen_by", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "policy_number"], ["policies.workspace_id", "policies.policy_number"],
            name="fk_family_head_policy_workspace", ondelete="CASCADE",
        ),
    )
    op.execute('ALTER TABLE "family_heads" ENABLE ROW LEVEL SECURITY')


def downgrade():
    op.drop_table("family_heads")
