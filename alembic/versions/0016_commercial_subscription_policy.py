"""Add versioned commercial subscription policy for Conecta."""
from alembic import op

revision = "0016_commercial_subscription_policy"
down_revision = "0015_password_reset_tokens"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE commercial_subscription_policies (
            id uuid PRIMARY KEY,
            version integer NOT NULL UNIQUE CHECK (version > 0),
            monthly_price_cents integer NOT NULL CHECK (monthly_price_cents BETWEEN 100 AND 1000000),
            grace_days integer NOT NULL DEFAULT 60 CHECK (grace_days BETWEEN 0 AND 180),
            pause_during_student_benefit boolean NOT NULL DEFAULT true,
            active boolean NOT NULL DEFAULT true,
            changed_by varchar(160) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_subscription_policy_active ON commercial_subscription_policies (active, version)")
    op.execute("""
        INSERT INTO commercial_subscription_policies
            (id, version, monthly_price_cents, grace_days, pause_during_student_benefit, active, changed_by)
        VALUES ('00000000-0000-4000-8000-000000000016', 1, 990, 60, true, true, 'system:initial-policy')
    """)


def downgrade():
    op.execute("DROP TABLE commercial_subscription_policies")
