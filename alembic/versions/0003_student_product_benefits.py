"""Track idempotent Student product benefits and calendar-month rules.

Revision ID: 0003_student_product_benefits
Revises: 0002_vivaion_student_integration
"""
from alembic import op

revision = "0003_student_product_benefits"
down_revision = "0002_vivaion_student_integration"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE benefit_rules ADD COLUMN duration_months integer")
    op.execute("ALTER TABLE benefit_rules DROP CONSTRAINT ck_exemption_duration_configured")
    op.execute("ALTER TABLE benefit_rules ADD CONSTRAINT ck_benefit_months CHECK (duration_months IS NULL OR duration_months > 0)")
    op.execute("ALTER TABLE benefit_rules ADD CONSTRAINT ck_benefit_single_duration_unit CHECK (duration_days IS NULL OR duration_months IS NULL)")
    op.execute("ALTER TABLE benefit_rules ADD CONSTRAINT ck_exemption_duration_configured CHECK (benefit_type <> 'exemption' OR duration_days IS NOT NULL OR duration_months IS NOT NULL)")
    op.execute("""
        CREATE TABLE student_product_benefits (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            provider varchar(40) NOT NULL CHECK (provider = 'vivaion_student'),
            source_reference varchar(64) NOT NULL,
            product_type varchar(32) NOT NULL CHECK (product_type IN ('pos_graduacao','formacao','curso_livre')),
            status varchar(16) NOT NULL CHECK (status IN ('active','revoked')),
            purchased_at timestamptz NOT NULL,
            source_changed_at timestamptz NOT NULL,
            last_event_id varchar(160) NOT NULL,
            benefit_months integer NOT NULL CHECK (benefit_months > 0),
            rule_version integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_student_benefit_source UNIQUE (provider, source_reference)
        )
    """)
    op.execute("CREATE INDEX ix_student_benefit_account_status ON student_product_benefits (account_id, status, purchased_at)")
    op.execute("""
        INSERT INTO benefit_rules (id, provider, product_reference, benefit_type, duration_days, duration_months, version, active)
        VALUES
          (gen_random_uuid(), 'vivaion_student', 'pos_graduacao', 'exemption', NULL, 12, 1, TRUE),
          (gen_random_uuid(), 'vivaion_student', 'formacao', 'exemption', NULL, 6, 1, TRUE),
          (gen_random_uuid(), 'vivaion_student', 'curso_livre', 'exemption', NULL, 3, 1, TRUE)
    """)


def downgrade():
    op.execute("DELETE FROM benefit_rules WHERE provider='vivaion_student' AND version=1 AND product_reference IN ('pos_graduacao','formacao','curso_livre')")
    op.execute("DROP TABLE student_product_benefits")
    op.execute("ALTER TABLE benefit_rules DROP CONSTRAINT ck_exemption_duration_configured")
    op.execute("ALTER TABLE benefit_rules DROP CONSTRAINT ck_benefit_single_duration_unit")
    op.execute("ALTER TABLE benefit_rules DROP CONSTRAINT ck_benefit_months")
    op.execute("ALTER TABLE benefit_rules DROP COLUMN duration_months")
    op.execute("ALTER TABLE benefit_rules ADD CONSTRAINT ck_exemption_duration_configured CHECK (benefit_type <> 'exemption' OR duration_days IS NOT NULL)")
