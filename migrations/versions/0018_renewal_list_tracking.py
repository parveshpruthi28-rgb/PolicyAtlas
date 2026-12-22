"""Add per-policy renewal status and follow-up details to saved lists."""
import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "renewal_list_entries",
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("list_id", sa.String(length=36), nullable=False),
        sa.Column("policy_number", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="not_contacted"),
        sa.Column("contact_date", sa.Date(), nullable=True),
        sa.Column("contact_channel", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("next_follow_up_date", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('not_contacted', 'reached', 'will_pay', 'payment_reported', "
            "'renewal_confirmed', 'needs_revival_help', 'closed')",
            name="ck_renewal_list_entry_status",
        ),
        sa.CheckConstraint(
            "contact_channel IS NULL OR contact_channel IN "
            "('call', 'whatsapp', 'sms', 'email', 'in_person', 'other')",
            name="ck_renewal_list_entry_channel",
        ),
        sa.CheckConstraint("length(note) <= 500", name="ck_renewal_list_entry_note_length"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(
            ["workspace_id", "list_id"], ["renewal_lists.workspace_id", "renewal_lists.id"],
            name="fk_renewal_list_entry_list", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("workspace_id", "list_id", "policy_number"),
    )
    op.create_index(
        "ix_renewal_list_entries_next_follow_up", "renewal_list_entries",
        ["workspace_id", "next_follow_up_date"],
    )
    op.execute('ALTER TABLE "renewal_list_entries" ENABLE ROW LEVEL SECURITY')
    op.execute("""
        INSERT INTO renewal_list_entries
            (workspace_id, list_id, policy_number, status, note, updated_at, updated_by)
        SELECT workspace_id, id, jsonb_array_elements_text(policy_numbers),
               'not_contacted', '', CURRENT_TIMESTAMP, created_by
        FROM renewal_lists
    """)


def downgrade():
    op.drop_index("ix_renewal_list_entries_next_follow_up", table_name="renewal_list_entries")
    op.drop_table("renewal_list_entries")
