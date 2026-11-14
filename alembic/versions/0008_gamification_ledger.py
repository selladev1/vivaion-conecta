"""Add versioned gamification configuration and immutable point ledger."""
from alembic import op

revision = "0008_gamification_ledger"
down_revision = "0007_dashboard_admin_bff"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE gamification_configs (
            id uuid PRIMARY KEY,
            config_type varchar(16) NOT NULL CHECK (config_type IN ('rule','badge')),
            config_key varchar(80) NOT NULL,
            version_number integer NOT NULL CHECK (version_number > 0),
            status varchar(16) NOT NULL CHECK (status IN ('draft','published','archived')),
            title varchar(160) NOT NULL,
            payload jsonb NOT NULL,
            created_by varchar(160) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz,
            effective_at timestamptz,
            CONSTRAINT uq_gamification_config_version UNIQUE (config_type, config_key, version_number)
        )
    """)
    op.execute("CREATE INDEX ix_gamification_config_lookup ON gamification_configs (config_type, config_key, status, effective_at)")
    op.execute("""
        CREATE TABLE gamification_point_ledger (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            event_key varchar(80) NOT NULL,
            source_reference varchar(160) NOT NULL,
            rule_key varchar(80) NOT NULL,
            rule_version integer NOT NULL CHECK (rule_version > 0),
            points_delta integer NOT NULL CHECK (points_delta <> 0),
            idempotency_key varchar(160) NOT NULL UNIQUE,
            award_snapshot jsonb NOT NULL,
            reversal_of uuid REFERENCES gamification_point_ledger(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_gamification_ledger_account_created ON gamification_point_ledger (account_id, created_at DESC)")
    op.execute("""
        CREATE FUNCTION prevent_gamification_history_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'Gamification history is append-only';
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE FUNCTION prevent_published_gamification_config_mutation() RETURNS trigger AS $$
        BEGIN
            IF OLD.status IN ('published','archived') THEN
                RAISE EXCEPTION 'Published gamification configuration is immutable';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("CREATE TRIGGER trg_gamification_ledger_immutable BEFORE UPDATE OR DELETE ON gamification_point_ledger FOR EACH ROW EXECUTE FUNCTION prevent_gamification_history_mutation()")
    op.execute("CREATE TRIGGER trg_gamification_config_immutable BEFORE UPDATE OR DELETE ON gamification_configs FOR EACH ROW EXECUTE FUNCTION prevent_published_gamification_config_mutation()")


def downgrade():
    op.execute("DROP TRIGGER trg_gamification_config_immutable ON gamification_configs")
    op.execute("DROP TRIGGER trg_gamification_ledger_immutable ON gamification_point_ledger")
    op.execute("DROP FUNCTION prevent_published_gamification_config_mutation()")
    op.execute("DROP FUNCTION prevent_gamification_history_mutation()")
    op.execute("DROP TABLE gamification_point_ledger")
    op.execute("DROP TABLE gamification_configs")
