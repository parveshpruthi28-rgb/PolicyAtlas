"""Immutable per-policy FC Codes, independent of imported family codes."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspaces", sa.Column("last_fc_number", sa.BigInteger(), nullable=False, server_default="0"))
    op.create_check_constraint("ck_workspace_fc_counter", "workspaces", "last_fc_number >= 0")
    op.add_column("policy_metadata", sa.Column("fc_code", sa.Text(), nullable=True))
    # Existing active and archived policies get stable, deterministic numbers.
    # Do not change policy values, metadata versions, or business timestamps.
    op.execute("""
        WITH numbered AS (
            SELECT workspace_id, policy_number,
                   row_number() OVER (PARTITION BY workspace_id ORDER BY created_at, policy_number) AS n
            FROM policy_metadata
        )
        UPDATE policy_metadata AS m
        SET fc_code = 'fc' || lpad(n.n::text, greatest(3, length(n.n::text)), '0')
        FROM numbered AS n
        WHERE m.workspace_id = n.workspace_id AND m.policy_number = n.policy_number
    """)
    op.execute("""
        UPDATE workspaces AS w SET last_fc_number = (
            SELECT count(*) FROM policy_metadata AS m WHERE m.workspace_id = w.id
        )
    """)
    op.alter_column("policy_metadata", "fc_code", nullable=False)
    op.create_unique_constraint("uq_policy_fc_code", "policy_metadata", ["workspace_id", "fc_code"])
    op.create_check_constraint("ck_policy_fc_code", "policy_metadata",
                               "fc_code ~ '^fc[0-9]{3,19}$' AND substring(fc_code FROM 3)::numeric > 0")
    op.execute("""
        CREATE FUNCTION policyatlas_policy_fc_code() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE n bigint;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.fc_code IS DISTINCT FROM OLD.fc_code
                   OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id THEN
                    RAISE EXCEPTION 'FC Code and its workspace cannot be changed';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.fc_code IS NULL THEN
                UPDATE workspaces SET last_fc_number = last_fc_number + 1
                WHERE id = NEW.workspace_id RETURNING last_fc_number INTO STRICT n;
                NEW.fc_code := 'fc' || lpad(n::text, greatest(3, length(n::text)), '0');
            ELSE
                -- Trusted backup restores preserve codes and advance the counter.
                IF NEW.fc_code !~ '^fc[0-9]{3,19}$' THEN
                    RAISE EXCEPTION 'Invalid FC Code';
                END IF;
                n := substring(NEW.fc_code FROM 3)::bigint;
                UPDATE workspaces SET last_fc_number = greatest(last_fc_number, n)
                WHERE id = NEW.workspace_id;
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER policy_fc_code
        BEFORE INSERT OR UPDATE OF fc_code, workspace_id ON policy_metadata
        FOR EACH ROW EXECUTE FUNCTION policyatlas_policy_fc_code()
    """)


def downgrade():
    op.execute("DROP TRIGGER policy_fc_code ON policy_metadata")
    op.execute("DROP FUNCTION policyatlas_policy_fc_code()")
    op.drop_constraint("ck_policy_fc_code", "policy_metadata", type_="check")
    op.drop_constraint("uq_policy_fc_code", "policy_metadata", type_="unique")
    op.drop_column("policy_metadata", "fc_code")
    op.drop_constraint("ck_workspace_fc_counter", "workspaces", type_="check")
    op.drop_column("workspaces", "last_fc_number")
