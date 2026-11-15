"""Create Conecta-owned subscription and payment ledgers."""
from alembic import op

revision = "0017_billing_ledger"
down_revision = "0016_commercial_policy"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE commercial_subscriptions (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            professional_id uuid REFERENCES professional_profiles(id) ON DELETE RESTRICT,
            provider varchar(32) NOT NULL CHECK (provider IN ('appmax','eduzz')),
            provider_subscription_id varchar(96) NOT NULL,
            status varchar(32) NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','active','paused','past_due','canceled','suspended','expired','review')),
            provider_status varchar(32),
            monthly_price_cents integer NOT NULL CHECK (monthly_price_cents BETWEEN 100 AND 1000000),
            policy_version integer NOT NULL CHECK (policy_version > 0),
            current_period_starts_at timestamptz,
            current_period_ends_at timestamptz,
            next_billing_at timestamptz,
            paused_at timestamptz,
            paused_until timestamptz,
            canceled_at timestamptz,
            last_verified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_commercial_subscription_provider_id UNIQUE (provider, provider_subscription_id),
            CONSTRAINT ck_commercial_subscription_period CHECK (
                current_period_ends_at IS NULL OR current_period_starts_at IS NULL
                OR current_period_ends_at > current_period_starts_at
            )
        )
    """)
    op.execute("CREATE INDEX ix_commercial_subscription_account_status ON commercial_subscriptions (account_id, status, updated_at)")
    op.execute("CREATE INDEX ix_commercial_subscription_due ON commercial_subscriptions (status, next_billing_at)")
    op.execute("""
        CREATE TABLE commercial_payments (
            id uuid PRIMARY KEY,
            subscription_id uuid NOT NULL REFERENCES commercial_subscriptions(id) ON DELETE RESTRICT,
            provider varchar(32) NOT NULL CHECK (provider IN ('appmax','eduzz')),
            provider_order_id varchar(96) NOT NULL,
            amount_cents integer NOT NULL CHECK (amount_cents >= 0),
            refunded_amount_cents integer NOT NULL DEFAULT 0
                CHECK (refunded_amount_cents >= 0 AND refunded_amount_cents <= amount_cents),
            currency varchar(3) NOT NULL DEFAULT 'BRL',
            status varchar(32) NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','paid','failed','partially_refunded','refunded','chargeback_pending','chargeback_lost','chargeback_won')),
            paid_at timestamptz,
            settled_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_commercial_payment_provider_order UNIQUE (provider, provider_order_id)
        )
    """)
    op.execute("CREATE INDEX ix_commercial_payment_subscription_created ON commercial_payments (subscription_id, created_at)")
    op.execute("CREATE INDEX ix_commercial_payment_status_created ON commercial_payments (status, created_at)")


def downgrade():
    op.execute("DROP TABLE commercial_payments")
    op.execute("DROP TABLE commercial_subscriptions")
