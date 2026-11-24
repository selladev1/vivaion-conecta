"""Allow future Student product natures under configured benefit rules.

Revision ID: 0035_flexible_product_types
Revises: 0034_dashboard_reviewer_links
"""
from alembic import op

revision = "0035_flexible_product_types"
down_revision = "0034_dashboard_reviewer_links"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET lock_timeout = '2s'")
    op.execute("ALTER TABLE student_product_benefits DROP CONSTRAINT ck_student_benefit_product_type")
    op.execute("ALTER TABLE student_product_benefits ADD CONSTRAINT ck_student_benefit_product_type CHECK (length(product_type) BETWEEN 2 AND 32 AND product_type = lower(product_type))")
    op.execute("ALTER TABLE student_course_completions DROP CONSTRAINT student_course_completions_product_type_check")
    op.execute("ALTER TABLE student_course_completions ADD CONSTRAINT ck_student_course_completion_type CHECK (length(product_type) BETWEEN 2 AND 32 AND product_type = lower(product_type))")


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM student_product_benefits WHERE product_type NOT IN ('pos_graduacao','formacao','curso_livre','mentoria','evento','imersao','seminario','outro'))
               OR EXISTS (SELECT 1 FROM student_course_completions WHERE product_type NOT IN ('pos_graduacao','formacao','curso_livre','mentoria','evento','imersao','seminario','outro')) THEN
                RAISE EXCEPTION 'Cannot downgrade while custom Student product nature rows exist';
            END IF;
        END $$
    """)
    op.execute("ALTER TABLE student_product_benefits DROP CONSTRAINT ck_student_benefit_product_type")
    op.execute("ALTER TABLE student_product_benefits ADD CONSTRAINT ck_student_benefit_product_type CHECK (product_type IN ('pos_graduacao','formacao','curso_livre','mentoria','evento','imersao','seminario','outro'))")
    op.execute("ALTER TABLE student_course_completions DROP CONSTRAINT ck_student_course_completion_type")
    op.execute("ALTER TABLE student_course_completions ADD CONSTRAINT student_course_completions_product_type_check CHECK (product_type IN ('pos_graduacao','formacao','curso_livre','mentoria','evento','imersao','seminario','outro'))")
