"""Allocate new families from FC00001; preserve existing codes and counters."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def replace_allocator(width):
    op.execute(f"""
        CREATE OR REPLACE FUNCTION policyatlas_policy_fc_code() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE n bigint;
        BEGIN
            NEW.fc_code := upper(NEW.fc_code);
            IF TG_OP = 'UPDATE' THEN
                IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id THEN
                    RAISE EXCEPTION 'FC Code workspace cannot be changed';
                END IF;
                IF NEW.fc_code IS NOT DISTINCT FROM OLD.fc_code THEN
                    RETURN NEW;
                END IF;
            END IF;
            IF NEW.fc_code IS NULL THEN
                IF TG_OP = 'UPDATE' THEN
                    RAISE EXCEPTION 'FC Code cannot be cleared';
                END IF;
                UPDATE workspaces SET last_fc_number = last_fc_number + 1
                WHERE id = NEW.workspace_id RETURNING last_fc_number INTO STRICT n;
                NEW.fc_code := 'FC' || lpad(n::text, greatest({width}, length(n::text)), '0');
            ELSE
                IF NEW.fc_code !~ '^FC[0-9]{{3,19}}$' THEN
                    RAISE EXCEPTION 'Invalid FC Code';
                END IF;
                n := substring(NEW.fc_code FROM 3)::bigint;
                UPDATE workspaces SET last_fc_number = greatest(last_fc_number, n)
                WHERE id = NEW.workspace_id;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                DELETE FROM family_heads
                WHERE workspace_id = OLD.workspace_id AND policy_number = OLD.policy_number;
            END IF;
            RETURN NEW;
        END;
        $$
    """)


def upgrade():
    replace_allocator(5)


def downgrade():
    replace_allocator(3)
