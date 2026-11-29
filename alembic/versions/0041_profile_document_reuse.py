"""Allow approved clean documents to be reused in later profile versions."""
from alembic import op

revision = "0041_profile_document_reuse"
down_revision = "0040_course_topics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE profile_version_document_references (
            profile_version_id uuid NOT NULL REFERENCES profile_versions(id) ON DELETE CASCADE,
            document_id uuid NOT NULL REFERENCES professional_documents(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (profile_version_id, document_id)
        )
    """)
    op.execute("CREATE INDEX ix_profile_doc_reference_document ON profile_version_document_references (document_id)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_profile_doc_reference_document")
    op.execute("DROP TABLE profile_version_document_references")
