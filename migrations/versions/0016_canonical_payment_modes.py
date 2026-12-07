"""Normalize recognized payment-mode aliases and retain original values in change history."""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SELECT pg_advisory_xact_lock(hashtext('policyatlas:policy-writes'))")
    op.execute("CREATE TEMP TABLE payment_mode_originals ON COMMIT DROP AS SELECT workspace_id, policy_number, to_jsonb(policies) - 'workspace_id' AS original FROM policies")
    # A frozen mapping keeps migration behavior independent of future parsers.
    op.execute("""
        UPDATE policies SET mode = CASE
          WHEN regexp_replace(upper(mode), '[[:space:]._-]+', '', 'g') IN ('M','MLY','MONTHLY') THEN 'M'
          WHEN regexp_replace(upper(mode), '[[:space:]._-]+', '', 'g') IN ('Q','QLY','QUARTERLY') THEN 'Q'
          WHEN regexp_replace(upper(mode), '[[:space:]._-]+', '', 'g') IN ('H','HLY','HALFYEARLY','SEMIANNUAL','SEMIANNUALLY','SEMIYEARLY') THEN 'H'
          WHEN regexp_replace(upper(mode), '[[:space:]._-]+', '', 'g') IN ('Y','YLY','YEARLY','ANNUAL','ANNUALLY') THEN 'Y'
          WHEN regexp_replace(upper(mode), '[[:space:]._-]+', '', 'g') IN ('S','SP','SINGLE','SINGLEPREMIUM') THEN 'SINGLE'
          ELSE '' END
    """)

    op.execute("""
        INSERT INTO policy_changes (id, workspace_id, policy_number, action, "before", "after", changed_at, changed_by)
        SELECT md5(random()::text || clock_timestamp()::text || p.workspace_id || p.policy_number),
            p.workspace_id, p.policy_number, 'payment_mode_normalize', o.original,
            to_jsonb(p) - 'workspace_id', CURRENT_TIMESTAMP, 'migration:0016'
        FROM policies p JOIN payment_mode_originals o USING (workspace_id, policy_number)
        WHERE o.original->>'mode' IS DISTINCT FROM p.mode
    """)
    op.execute("""
        UPDATE policy_metadata m SET version = version + 1, updated_at = CURRENT_TIMESTAMP
        FROM policies p JOIN payment_mode_originals o USING (workspace_id, policy_number)
        WHERE m.workspace_id = p.workspace_id AND m.policy_number = p.policy_number
          AND o.original->>'mode' IS DISTINCT FROM p.mode
    """)


def downgrade():
    # Canonical modes remain valid with the previous application version.
    pass
