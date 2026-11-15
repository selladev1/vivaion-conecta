"""Add professional registration metadata and document categories."""
from alembic import op

revision = "0020_professional_registry_documents"
down_revision = "0019_checkout_attempts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE professional_documents ADD COLUMN document_type varchar(40) NOT NULL DEFAULT 'other'")
    op.execute("ALTER TABLE professional_documents ADD CONSTRAINT ck_document_type CHECK (document_type IN ('diploma','professional_registration','specialty_certificate','other'))")


def downgrade() -> None:
    op.execute("ALTER TABLE professional_documents DROP CONSTRAINT ck_document_type")
    op.execute("ALTER TABLE professional_documents DROP COLUMN document_type")
