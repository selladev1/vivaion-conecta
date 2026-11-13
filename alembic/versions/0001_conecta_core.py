"""Create isolated Conecta account, review and commercial ledgers.

Revision ID: 0001_conecta_core
Revises:
"""
from alembic import op

revision = "0001_conecta_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE accounts (
            id uuid PRIMARY KEY,
            email_normalized varchar(320) NOT NULL UNIQUE,
            status varchar(24) NOT NULL DEFAULT 'pending_verification'
                CHECK (status IN ('pending_verification','active','blocked','closed')),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE account_credentials (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
            password_hash varchar(256) NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE email_verification_tokens (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            token_hash varchar(64) NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_email_verification_account ON email_verification_tokens (account_id, expires_at)")
    op.execute("""
        CREATE TABLE account_sessions (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            token_hash varchar(64) NOT NULL UNIQUE,
            csrf_hash varchar(64) NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_account_sessions_account ON account_sessions (account_id, expires_at)")
    op.execute("""
        CREATE TABLE staff_memberships (
            account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE RESTRICT,
            role varchar(24) NOT NULL CHECK (role IN ('reviewer','admin')),
            active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE external_identities (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            issuer varchar(500) NOT NULL,
            subject varchar(500) NOT NULL,
            provider varchar(40) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_external_identity_issuer_subject UNIQUE (issuer, subject)
        )
    """)
    op.execute("""
        CREATE TABLE professional_profiles (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE RESTRICT,
            profession_code varchar(32) NOT NULL,
            professional_status varchar(24) NOT NULL DEFAULT 'pending'
                CHECK (professional_status IN ('pending','approved','rejected','suspended')),
            suspended boolean NOT NULL DEFAULT false,
            approved_version_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE profile_versions (
            id uuid PRIMARY KEY,
            professional_id uuid NOT NULL REFERENCES professional_profiles(id) ON DELETE CASCADE,
            version_number integer NOT NULL CHECK (version_number > 0),
            content json NOT NULL,
            status varchar(24) NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft','pending_review','approved','rejected')),
            submitted_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_profile_version_number UNIQUE (professional_id, version_number),
            CONSTRAINT uq_profile_version_owner UNIQUE (id, professional_id)
        )
    """)
    op.execute("""
        ALTER TABLE professional_profiles
        ADD CONSTRAINT fk_professional_approved_version
        FOREIGN KEY (approved_version_id, id)
        REFERENCES profile_versions(id, professional_id) ON DELETE RESTRICT
    """)
    op.execute("""
        CREATE TABLE review_decisions (
            id uuid PRIMARY KEY,
            profile_version_id uuid NOT NULL UNIQUE REFERENCES profile_versions(id) ON DELETE RESTRICT,
            reviewer_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            reviewer_role varchar(24) NOT NULL CHECK (reviewer_role IN ('reviewer','admin')),
            decision varchar(24) NOT NULL CHECK (decision IN ('approved','rejected','changes_requested')),
            reason varchar(2000) NOT NULL,
            decided_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE professional_documents (
            id uuid PRIMARY KEY,
            profile_version_id uuid NOT NULL REFERENCES profile_versions(id) ON DELETE RESTRICT,
            object_key varchar(512) NOT NULL UNIQUE,
            sha256 varchar(64) NOT NULL,
            media_type varchar(120) NOT NULL,
            size_bytes integer NOT NULL CHECK (size_bytes > 0),
            scan_status varchar(24) NOT NULL DEFAULT 'quarantined'
                CHECK (scan_status IN ('quarantined','clean','rejected')),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE commercial_entitlements (
            id uuid PRIMARY KEY,
            professional_id uuid NOT NULL REFERENCES professional_profiles(id) ON DELETE RESTRICT,
            status varchar(32) NOT NULL CHECK (status IN
                ('subscription_active','exemption_active','payment_pending','expired','revoked')),
            source varchar(32) NOT NULL CHECK (source IN ('subscription','student_link','purchase','manual')),
            source_reference varchar(160),
            starts_at timestamptz NOT NULL,
            expires_at timestamptz,
            rule_version integer,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_entitlement_active_window ON commercial_entitlements (professional_id, status, starts_at, expires_at)")
    op.execute("""
        CREATE TABLE benefit_rules (
            id uuid PRIMARY KEY,
            provider varchar(40) NOT NULL,
            product_reference varchar(160) NOT NULL,
            benefit_type varchar(32) NOT NULL CHECK (benefit_type IN ('exemption','subscription_credit')),
            duration_days integer CHECK (duration_days IS NULL OR duration_days > 0),
            version integer NOT NULL,
            active boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_benefit_rule_version UNIQUE (provider, product_reference, version),
            CONSTRAINT ck_exemption_duration_configured CHECK (benefit_type <> 'exemption' OR duration_days IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE TABLE provider_events (
            id uuid PRIMARY KEY,
            provider varchar(40) NOT NULL,
            provider_event_id varchar(160) NOT NULL,
            payload_sha256 varchar(64) NOT NULL,
            normalized_data json NOT NULL DEFAULT '{}'::json,
            processing_status varchar(24) NOT NULL DEFAULT 'received'
                CHECK (processing_status IN ('received','processed','ignored','failed')),
            received_at timestamptz NOT NULL DEFAULT now(),
            processed_at timestamptz,
            CONSTRAINT uq_provider_event UNIQUE (provider, provider_event_id)
        )
    """)
    op.execute("""
        CREATE TABLE audit_events (
            id uuid PRIMARY KEY,
            actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
            action varchar(100) NOT NULL,
            target_type varchar(80) NOT NULL,
            target_id varchar(160) NOT NULL,
            details json NOT NULL DEFAULT '{}'::json,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_professional_publication ON professional_profiles (professional_status, suspended)")


def downgrade():
    op.execute("DROP TABLE audit_events")
    op.execute("DROP TABLE provider_events")
    op.execute("DROP TABLE benefit_rules")
    op.execute("DROP TABLE commercial_entitlements")
    op.execute("DROP TABLE professional_documents")
    op.execute("DROP TABLE review_decisions")
    op.execute("ALTER TABLE professional_profiles DROP CONSTRAINT fk_professional_approved_version")
    op.execute("DROP TABLE profile_versions")
    op.execute("DROP TABLE professional_profiles")
    op.execute("DROP TABLE external_identities")
    op.execute("DROP TABLE staff_memberships")
    op.execute("DROP TABLE account_sessions")
    op.execute("DROP TABLE email_verification_tokens")
    op.execute("DROP TABLE account_credentials")
    op.execute("DROP TABLE accounts")
