"""Workspace ownership and membership, preserving the existing shared register."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None
DEFAULT = "00000000-0000-0000-0000-000000000001"
TABLES = (
    "policies",
    "uploaded_files",
    "imports",
    "import_rows",
    "policy_metadata",
    "policy_changes",
)


def upgrade():
    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("initialized", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_table(
        "user_profiles",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "workspace_memberships",
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id"), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("user_profiles.id"), primary_key=True),
        sa.Column("role", sa.Text(), nullable=False),
    )
    op.execute(
        sa.text(
            "INSERT INTO workspaces (id, name, created_at, initialized) VALUES (:id, 'Existing register', CURRENT_TIMESTAMP, false)"
        ).bindparams(id=DEFAULT)
    )
    for table in TABLES:
        op.add_column(
            table, sa.Column("workspace_id", sa.String(36), nullable=False, server_default=DEFAULT)
        )
        op.create_foreign_key(
            f"{table}_workspace_id_fkey", table, "workspaces", ["workspace_id"], ["id"]
        )
    for table, name in [
        ("policy_metadata", "policy_metadata_policy_number_fkey"),
        ("policy_changes", "policy_changes_policy_number_fkey"),
        ("uploaded_files", "uploaded_files_duplicate_of_id_fkey"),
        ("imports", "imports_uploaded_file_id_fkey"),
        ("import_rows", "import_rows_import_id_fkey"),
        ("policy_metadata", "policy_metadata_last_import_id_fkey"),
        ("policy_changes", "policy_changes_import_id_fkey"),
    ]:
        op.drop_constraint(name, table, type_="foreignkey")
    for table in ("policies", "policy_metadata"):
        op.drop_constraint(f"{table}_pkey", table, type_="primary")
        op.create_primary_key(f"{table}_pkey", table, ["workspace_id", "policy_number"])
    for table in ("uploaded_files", "imports"):
        op.create_unique_constraint(f"uq_{table}_workspace_id", table, ["workspace_id", "id"])
    for name, table, local, target, remote in [
        (
            "fk_uploaded_files_duplicate_workspace",
            "uploaded_files",
            "duplicate_of_id",
            "uploaded_files",
            "id",
        ),
        ("fk_imports_upload_workspace", "imports", "uploaded_file_id", "uploaded_files", "id"),
        ("fk_import_rows_import_workspace", "import_rows", "import_id", "imports", "id"),
        (
            "fk_metadata_policy_workspace",
            "policy_metadata",
            "policy_number",
            "policies",
            "policy_number",
        ),
        ("fk_metadata_import_workspace", "policy_metadata", "last_import_id", "imports", "id"),
        (
            "fk_changes_policy_workspace",
            "policy_changes",
            "policy_number",
            "policies",
            "policy_number",
        ),
        ("fk_changes_import_workspace", "policy_changes", "import_id", "imports", "id"),
    ]:
        op.create_foreign_key(
            name, table, target, ["workspace_id", local], ["workspace_id", remote]
        )
    # No browser Data API access; trusted backend credentials enforce membership.
    for table in ("workspaces", "user_profiles", "workspace_memberships"):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade():
    raise RuntimeError(
        "Workspace migration cannot be downgraded automatically; restore a pre-migration database snapshot"
    )
