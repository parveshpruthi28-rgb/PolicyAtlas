"""Store FC Codes in uppercase without changing family membership or numbering."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    # The existing FC trigger deletes head choices when a code changes. Disable
    # it for this case-only conversion, then rebuild the corresponding head keys.
    for key in ("policyatlas:file-operations", "policyatlas:policy-writes"):
        op.execute(f"SELECT pg_advisory_xact_lock(hashtext('{key}'))")
    op.execute("LOCK TABLE workspaces, policies, policy_metadata, family_heads IN SHARE ROW EXCLUSIVE MODE")
    op.execute("DROP TRIGGER policy_fc_code ON policy_metadata")
    op.drop_constraint("ck_policy_fc_code", "policy_metadata", type_="check")
    op.execute("UPDATE policy_metadata SET fc_code = upper(fc_code)")
    op.execute("""
        UPDATE family_heads SET f_code = upper(f_code),
            f_code_key = encode(sha256(convert_to(upper(f_code), 'UTF8')), 'hex')
    """)
    op.create_check_constraint("ck_policy_fc_code", "policy_metadata",
                               "fc_code ~ '^FC[0-9]{3,19}$' AND substring(fc_code FROM 3)::numeric > 0")
    op.execute("""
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
                NEW.fc_code := 'FC' || lpad(n::text, greatest(3, length(n::text)), '0');
            ELSE
                IF NEW.fc_code !~ '^FC[0-9]{3,19}$' THEN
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
    op.execute("""
        CREATE TRIGGER policy_fc_code
        BEFORE INSERT OR UPDATE OF fc_code, workspace_id ON policy_metadata
        FOR EACH ROW EXECUTE FUNCTION policyatlas_policy_fc_code()
    """)


def downgrade():
    raise RuntimeError("Uppercase FC Codes require an explicit reverse data migration or a database backup restore")
