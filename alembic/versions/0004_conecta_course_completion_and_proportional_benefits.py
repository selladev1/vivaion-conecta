"""Add course completion assertions and proportional benefit accounting.

Revision ID: 0004_conecta_course_lifecycle
Revises: 0003_student_product_benefits
"""
from alembic import op

revision = "0004_conecta_course_lifecycle"
down_revision = "0003_student_product_benefits"
branch_labels = None
depends_on = None


def upgrade():
    # Keep the legacy column/index so the previous HML release remains usable for rollback.
    op.execute("ALTER TABLE student_product_benefits ADD COLUMN access_released_at timestamptz")
    op.execute("UPDATE student_product_benefits SET access_released_at = purchased_at")
    op.execute("ALTER TABLE student_product_benefits ALTER COLUMN access_released_at SET NOT NULL")
    op.execute("""
        CREATE FUNCTION sync_student_benefit_release_date() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.access_released_at IS NULL THEN NEW.access_released_at := NEW.purchased_at; END IF;
          ELSIF NEW.purchased_at IS DISTINCT FROM OLD.purchased_at
             AND NEW.access_released_at IS NOT DISTINCT FROM OLD.access_released_at THEN
            NEW.access_released_at := NEW.purchased_at;
          END IF;
          RETURN NEW;
        END; $$ LANGUAGE plpgsql
    """)
    op.execute("CREATE TRIGGER trg_sync_student_benefit_release_date BEFORE INSERT OR UPDATE ON student_product_benefits FOR EACH ROW EXECUTE FUNCTION sync_student_benefit_release_date()")
    op.execute("ALTER TABLE student_product_benefits ADD COLUMN benefit_fraction numeric(6,5) NOT NULL DEFAULT 1")
    op.execute("ALTER TABLE student_product_benefits DROP CONSTRAINT student_product_benefits_product_type_check")
    op.execute("ALTER TABLE student_product_benefits ADD CONSTRAINT ck_student_benefit_product_type CHECK (product_type IN ('pos_graduacao','formacao','curso_livre','mentoria','evento','imersao','seminario','outro'))")
    op.execute("ALTER TABLE student_product_benefits ADD CONSTRAINT ck_student_benefit_fraction CHECK (benefit_fraction > 0 AND benefit_fraction <= 1)")
    op.execute("CREATE INDEX ix_student_benefit_account_release ON student_product_benefits (account_id, status, access_released_at)")
    op.execute("""
        CREATE TABLE student_course_completions (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            provider varchar(40) NOT NULL CHECK (provider = 'vivaion_student'),
            source_reference varchar(64) NOT NULL,
            product_type varchar(32) NOT NULL CHECK (product_type IN ('pos_graduacao','formacao','curso_livre','mentoria','evento','imersao','seminario','outro')),
            completed_at timestamptz NOT NULL,
            source_changed_at timestamptz NOT NULL,
            last_event_id varchar(160) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_student_course_completion_source UNIQUE (provider, source_reference)
        )
    """)
    op.execute("CREATE INDEX ix_student_course_completion_account ON student_course_completions (account_id, completed_at)")
    op.execute("""
        INSERT INTO benefit_rules (id, provider, product_reference, benefit_type, duration_days, duration_months, version, active)
        VALUES
          (gen_random_uuid(), 'vivaion_student', 'mentoria', 'exemption', NULL, 3, 1, TRUE),
          (gen_random_uuid(), 'vivaion_student', 'evento', 'exemption', NULL, 3, 1, TRUE),
          (gen_random_uuid(), 'vivaion_student', 'imersao', 'exemption', NULL, 3, 1, TRUE),
          (gen_random_uuid(), 'vivaion_student', 'seminario', 'exemption', NULL, 3, 1, TRUE),
          (gen_random_uuid(), 'vivaion_student', 'outro', 'exemption', NULL, 3, 1, TRUE)
    """)


def downgrade():
    op.execute("DELETE FROM benefit_rules WHERE provider='vivaion_student' AND version=1 AND product_reference IN ('mentoria','evento','imersao','seminario','outro')")
    op.execute("DROP TABLE student_course_completions")
    op.execute("DROP INDEX ix_student_benefit_account_release")
    op.execute("ALTER TABLE student_product_benefits DROP CONSTRAINT ck_student_benefit_fraction")
    op.execute("ALTER TABLE student_product_benefits DROP CONSTRAINT student_product_benefits_product_type_check")
    op.execute("ALTER TABLE student_product_benefits ADD CONSTRAINT ck_student_benefit_product_type CHECK (product_type IN ('pos_graduacao','formacao','curso_livre'))")
    op.execute("ALTER TABLE student_product_benefits DROP COLUMN benefit_fraction")
    op.execute("DROP TRIGGER trg_sync_student_benefit_release_date ON student_product_benefits")
    op.execute("DROP FUNCTION sync_student_benefit_release_date()")
    op.execute("ALTER TABLE student_product_benefits DROP COLUMN access_released_at")
