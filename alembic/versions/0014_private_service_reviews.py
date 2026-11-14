"""Add private, moderated service ratings and one-use attestation links."""
from alembic import op

revision = "0014_private_service_reviews"
down_revision = "0013_benefit_notices"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE account_contacts (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            full_name varchar(120) NOT NULL CHECK (length(trim(full_name)) >= 2),
            phone_e164 varchar(16) NOT NULL,
            consent_version varchar(40) NOT NULL,
            consented_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE service_review_invitations (
            id uuid PRIMARY KEY,
            professional_id uuid NOT NULL REFERENCES professional_profiles(id) ON DELETE RESTRICT,
            issuer_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            token_hash varchar(64) NOT NULL UNIQUE,
            service_completed_at timestamptz NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'active'
                CHECK (status IN ('active','claimed','used','revoked')),
            claimed_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
            expires_at timestamptz NOT NULL,
            claimed_at timestamptz,
            used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_service_review_invitation_claim CHECK (
                (status = 'active' AND claimed_account_id IS NULL AND claimed_at IS NULL AND used_at IS NULL) OR
                (status = 'claimed' AND claimed_account_id IS NOT NULL AND claimed_at IS NOT NULL AND used_at IS NULL) OR
                (status = 'used' AND claimed_account_id IS NOT NULL AND claimed_at IS NOT NULL AND used_at IS NOT NULL) OR
                status = 'revoked'
            )
        )
    """)
    op.execute("CREATE INDEX ix_service_review_invitation_target ON service_review_invitations (professional_id, status, expires_at)")
    op.execute("""
        CREATE TABLE service_reviews (
            id uuid PRIMARY KEY,
            invitation_id uuid NOT NULL UNIQUE REFERENCES service_review_invitations(id) ON DELETE RESTRICT,
            professional_id uuid NOT NULL REFERENCES professional_profiles(id) ON DELETE RESTRICT,
            reviewer_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            stars integer NOT NULL CHECK (stars BETWEEN 1 AND 5),
            status varchar(24) NOT NULL DEFAULT 'pending_email'
                CHECK (status IN ('pending_email','pending_review','approved','rejected')),
            email_verified_at timestamptz,
            submitted_at timestamptz NOT NULL,
            moderator_actor_id varchar(160),
            moderation_reason varchar(500),
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_service_review_email CHECK (
                (status = 'pending_email' AND email_verified_at IS NULL AND decided_at IS NULL) OR
                (status <> 'pending_email' AND email_verified_at IS NOT NULL)
            ),
            CONSTRAINT ck_service_review_decision CHECK (
                (status IN ('approved','rejected') AND decided_at IS NOT NULL AND moderator_actor_id IS NOT NULL) OR
                (status IN ('pending_email','pending_review') AND decided_at IS NULL AND moderator_actor_id IS NULL)
            )
        )
    """)
    op.execute("CREATE INDEX ix_service_review_queue ON service_reviews (status, submitted_at, id)")
    op.execute("CREATE INDEX ix_service_review_target ON service_reviews (professional_id, status, created_at)")
    op.execute("CREATE INDEX ix_service_review_reviewer ON service_reviews (reviewer_account_id, professional_id, created_at)")


def downgrade():
    op.execute("DROP TABLE service_reviews")
    op.execute("DROP TABLE service_review_invitations")
    op.execute("DROP TABLE account_contacts")
