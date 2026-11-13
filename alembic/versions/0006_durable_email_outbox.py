"""Persist Student activation email delivery with idempotent retries."""
from alembic import op

revision = "0006_durable_email_outbox"
down_revision = "0005_review_changes_requested"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE email_outbox (
            id uuid PRIMARY KEY,
            provider varchar(40) NOT NULL CHECK (provider = 'vivaion_student'),
            provider_event_id varchar(160) NOT NULL,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            template varchar(40) NOT NULL CHECK (template IN ('password_setup')),
            status varchar(16) NOT NULL CHECK (status IN ('pending','processing','sent','dead')),
            attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            locked_at timestamptz,
            sent_at timestamptz,
            last_error_code varchar(48),
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_email_outbox_provider_event_template UNIQUE (provider, provider_event_id, template)
        )
    """)
    op.execute("CREATE INDEX ix_email_outbox_pending ON email_outbox (status, next_attempt_at, created_at)")


def downgrade():
    op.execute("DROP TABLE email_outbox")
