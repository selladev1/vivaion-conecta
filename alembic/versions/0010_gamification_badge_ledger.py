"""Add append-only badge award and revocation ledger."""
from alembic import op

revision = "0010_gamification_badge_ledger"
down_revision = "0009_initial_gamification_rules"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE gamification_badge_ledger (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            badge_key varchar(80) NOT NULL,
            badge_version integer NOT NULL CHECK (badge_version > 0),
            action varchar(16) NOT NULL CHECK (action IN ('awarded','revoked')),
            source_reference varchar(160) NOT NULL,
            idempotency_key varchar(160) NOT NULL UNIQUE,
            event_snapshot jsonb NOT NULL,
            reversal_of uuid REFERENCES gamification_badge_ledger(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_gamification_badge_reversal CHECK (
                (action = 'awarded' AND reversal_of IS NULL) OR
                (action = 'revoked' AND reversal_of IS NOT NULL)
            )
        )
    """)
    op.execute("CREATE INDEX ix_gamification_badge_account_created ON gamification_badge_ledger (account_id, created_at DESC)")
    op.execute("CREATE INDEX ix_gamification_badge_lookup ON gamification_badge_ledger (account_id, badge_key, badge_version, action)")
    op.execute("CREATE TRIGGER trg_gamification_badge_ledger_immutable BEFORE UPDATE OR DELETE ON gamification_badge_ledger FOR EACH ROW EXECUTE FUNCTION prevent_gamification_history_mutation()")


def downgrade():
    op.execute("DROP TRIGGER trg_gamification_badge_ledger_immutable ON gamification_badge_ledger")
    op.execute("DROP TABLE gamification_badge_ledger")
