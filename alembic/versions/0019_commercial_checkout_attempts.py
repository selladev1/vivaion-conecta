"""Store an idempotent, minimal link for Appmax checkout attempts."""
from alembic import op

revision = "0019_checkout_attempts"
down_revision = "0018_billing_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE commercial_checkout_attempts (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            professional_id uuid REFERENCES professional_profiles(id) ON DELETE RESTRICT,
            provider varchar(32) NOT NULL DEFAULT 'appmax' CHECK (provider = 'appmax'),
            idempotency_key varchar(64) NOT NULL,
            provider_customer_id varchar(96),
            provider_order_id varchar(96) UNIQUE,
            provider_subscription_id varchar(96) UNIQUE,
            status varchar(32) NOT NULL CHECK (status IN ('initiating','payment_pending','processing','authorized','active','failed','canceled','review')),
            amount_cents integer NOT NULL CHECK (amount_cents BETWEEN 100 AND 1000000),
            policy_version integer NOT NULL CHECK (policy_version > 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_checkout_attempt_account_key UNIQUE (account_id, idempotency_key)
        )
    """)
    op.execute("CREATE INDEX ix_checkout_attempt_account_status ON commercial_checkout_attempts (account_id, status, updated_at)")


def downgrade() -> None:
    op.execute("DROP TABLE commercial_checkout_attempts")
