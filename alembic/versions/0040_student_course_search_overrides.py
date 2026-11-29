"""Store Conecta search topics for production Student courses in the HML database."""
from alembic import op

revision = "0040_student_course_search_overrides"
down_revision = "0039_prof_evidence_options"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE student_course_catalog_mappings (
            student_course_id uuid PRIMARY KEY,
            course_title varchar(255) NOT NULL,
            search_topics json NOT NULL DEFAULT '[]',
            updated_by varchar(160) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_student_course_mapping_title CHECK (length(trim(course_title)) BETWEEN 2 AND 255)
        )
    """)
    op.execute("CREATE INDEX ix_student_course_mapping_updated ON student_course_catalog_mappings (updated_at)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_student_course_mapping_updated")
    op.execute("DROP TABLE student_course_catalog_mappings")
