"""Use shared FC Codes for families; retain imported F Codes as source data."""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("DROP TRIGGER policy_fc_code ON policy_metadata")
    op.drop_constraint("uq_policy_fc_code", "policy_metadata", type_="unique")
    # Keep existing families together, choosing their lowest already-assigned FC.
    # Blank imported codes stay separate. Include archived members as well.
    op.execute("""
        WITH families AS (
            SELECT p.workspace_id, p.f_code,
                   (array_agg(m.fc_code ORDER BY substring(m.fc_code FROM 3)::numeric, m.fc_code))[1] AS code
            FROM policies p JOIN policy_metadata m USING (workspace_id, policy_number)
            WHERE btrim(p.f_code, E' \\t\\r\\n') <> ''
            GROUP BY p.workspace_id, p.f_code
        )
        UPDATE policy_metadata m SET fc_code = f.code
        FROM policies p JOIN families f USING (workspace_id, f_code)
        WHERE m.workspace_id = p.workspace_id AND m.policy_number = p.policy_number
    """)
    # Storage column names in family_heads remain compatible with older backups;
    # from this revision they contain FC Codes, not imported F Codes.
    # Rebuild the keys in one transaction: an imported F Code may itself be
    # named fc001, so updating keys in place could collide with another old key.
    op.execute("""
        CREATE TEMP TABLE policyatlas_fc_head_conversion ON COMMIT DROP AS
        SELECT h.workspace_id,
               encode(sha256(convert_to(m.fc_code, 'UTF8')), 'hex') AS f_code_key,
               m.fc_code AS f_code, h.policy_number, h.revision, h.chosen_at, h.chosen_by
        FROM family_heads h JOIN policy_metadata m
          ON h.workspace_id = m.workspace_id AND h.policy_number = m.policy_number
    """)
    op.execute("DELETE FROM family_heads")
    op.execute("""
        INSERT INTO family_heads (workspace_id, f_code_key, f_code, policy_number, revision, chosen_at, chosen_by)
        SELECT workspace_id, f_code_key, f_code, policy_number, revision, chosen_at, chosen_by
        FROM policyatlas_fc_head_conversion
    """)
    op.create_index("ix_policy_family_fc_code", "policy_metadata", ["workspace_id", "fc_code"])
    op.execute("""
        CREATE OR REPLACE FUNCTION policyatlas_policy_fc_code() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE n bigint;
        BEGIN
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
                NEW.fc_code := 'fc' || lpad(n::text, greatest(3, length(n::text)), '0');
            ELSE
                IF NEW.fc_code !~ '^fc[0-9]{3,19}$' THEN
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
    # Shared family codes cannot safely become unique per-policy codes again.
    raise RuntimeError("FC family migration cannot be downgraded automatically; restore a pre-migration database backup")
