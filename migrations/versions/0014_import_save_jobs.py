"""Persistent background import saves and progress."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "import_save_jobs",
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("import_id", sa.String(36), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("decisions", postgresql.JSONB(), nullable=False),
        sa.Column("progress", postgresql.JSONB(), nullable=False),
        sa.Column("result", postgresql.JSONB()),
        sa.Column("error", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("workspace_id", "import_id", name="uq_import_save_job"),
        sa.ForeignKeyConstraint(["workspace_id", "import_id"], ["imports.workspace_id", "imports.id"],
                                name="fk_import_save_job_import", ondelete="CASCADE"),
    )
    op.create_index("ix_import_save_job_status", "import_save_jobs", ["status"])
    op.execute('ALTER TABLE "import_save_jobs" ENABLE ROW LEVEL SECURITY')


def downgrade():
    op.drop_table("import_save_jobs")
