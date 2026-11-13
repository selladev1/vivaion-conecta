"""Add signed Vivaion student affiliation and password setup capability.

Revision ID: 0002_vivaion_student_integration
Revises: 0001_conecta_core
"""
from alembic import op

revision = "0002_vivaion_student_integration"
down_revision = "0001_conecta_core"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE password_setup_tokens (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            token_hash varchar(64) NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_password_setup_expiry ON password_setup_tokens (expires_at)")
    op.execute("""
        CREATE TABLE student_affiliations (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            issuer varchar(500) NOT NULL,
            subject varchar(500) NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'active'
                CHECK (status IN ('active','revoked')),
            last_event_id varchar(160) NOT NULL,
            source_changed_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_student_affiliation_issuer_subject UNIQUE (issuer, subject)
        )
    """)
    op.execute("CREATE INDEX ix_student_affiliation_status ON student_affiliations (status)")


def downgrade():
    op.execute("DROP TABLE student_affiliations")
    op.execute("DROP TABLE password_setup_tokens")
