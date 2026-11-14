"""Add in-account expiry reminders and durable email payloads."""
from alembic import op

revision = "0013_benefit_notices"
down_revision = "0012_account_cpf_fingerprint"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE email_outbox ADD COLUMN payload_json jsonb NOT NULL DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE email_outbox DROP CONSTRAINT email_outbox_provider_check")
    op.execute("ALTER TABLE email_outbox ADD CONSTRAINT email_outbox_provider_check CHECK (provider IN ('vivaion_student','conecta_notifications'))")
    op.execute("ALTER TABLE email_outbox DROP CONSTRAINT email_outbox_template_check")
    op.execute("ALTER TABLE email_outbox ADD CONSTRAINT email_outbox_template_check CHECK (template IN ('password_setup','benefit_expiry'))")
    op.execute("""
        CREATE TABLE account_notifications (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            notification_key varchar(160) NOT NULL,
            category varchar(40) NOT NULL CHECK (category IN ('benefit_expiry')),
            title varchar(200) NOT NULL,
            message varchar(1000) NOT NULL,
            payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
            benefit_expires_at timestamptz,
            read_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_account_notification_key UNIQUE (account_id, notification_key)
        )
    """)
    op.execute("CREATE INDEX ix_account_notifications_account_created ON account_notifications (account_id, created_at DESC)")


def downgrade():
    op.execute("DROP TABLE account_notifications")
    op.execute("ALTER TABLE email_outbox DROP CONSTRAINT email_outbox_provider_check")
    op.execute("ALTER TABLE email_outbox ADD CONSTRAINT email_outbox_provider_check CHECK (provider = 'vivaion_student')")
    op.execute("ALTER TABLE email_outbox DROP CONSTRAINT email_outbox_template_check")
    op.execute("ALTER TABLE email_outbox ADD CONSTRAINT email_outbox_template_check CHECK (template IN ('password_setup'))")
    op.execute("ALTER TABLE email_outbox DROP COLUMN payload_json")
