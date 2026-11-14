"""Add expiring, single-use password reset capabilities."""
from alembic import op

revision = "0015_password_reset_tokens"
down_revision = "0014_private_service_reviews"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE password_reset_tokens (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            token_hash varchar(64) NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_password_reset_account ON password_reset_tokens (account_id, created_at)")
    op.execute("CREATE INDEX ix_password_reset_expiry ON password_reset_tokens (expires_at)")


def downgrade():
    op.execute("DROP TABLE password_reset_tokens")
