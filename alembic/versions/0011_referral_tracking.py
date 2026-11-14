"""Track referral attribution until the invited account verifies its email."""
from alembic import op

revision = "0011_referral_tracking"
down_revision = "0010_gamification_badge_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE account_referral_codes (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE RESTRICT,
            code varchar(64) NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE referral_attributions (
            id uuid PRIMARY KEY,
            referrer_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            referred_account_id uuid NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE RESTRICT,
            referral_code varchar(64) NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','verified','disqualified')),
            created_at timestamptz NOT NULL DEFAULT now(),
            verified_at timestamptz,
            CONSTRAINT ck_referral_not_self CHECK (referrer_account_id <> referred_account_id)
        )
    """)
    op.execute("CREATE INDEX ix_referral_referrer_status ON referral_attributions (referrer_account_id, status, created_at DESC)")
    op.execute("""
        CREATE TRIGGER trg_referral_attribution_immutable BEFORE DELETE ON referral_attributions
        FOR EACH ROW EXECUTE FUNCTION prevent_gamification_history_mutation()
    """)


def downgrade():
    op.execute("DROP TRIGGER trg_referral_attribution_immutable ON referral_attributions")
    op.execute("DROP TABLE referral_attributions")
    op.execute("DROP TABLE account_referral_codes")
