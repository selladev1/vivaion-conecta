"""Store private billing contact and consent separately from the public profile."""
from alembic import op

revision = "0018_billing_identity"
down_revision = "0017_billing_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE account_billing_profiles (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            full_name varchar(120) NOT NULL CHECK (length(trim(full_name)) BETWEEN 2 AND 120),
            phone_e164 varchar(16) NOT NULL CHECK (phone_e164 ~ '^[+][1-9][0-9]{7,14}$'),
            consent_version varchar(40) NOT NULL,
            consented_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)


def downgrade():
    op.execute("DROP TABLE account_billing_profiles")
