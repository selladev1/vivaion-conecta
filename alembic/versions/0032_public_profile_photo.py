"""Support consented public profile photos."""
from alembic import op

revision = "0032_public_profile_photo"
down_revision = "0031_student_benefit_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_document_type", "professional_documents", type_="check")
    op.create_check_constraint(
        "ck_document_type", "professional_documents",
        "document_type IN ('diploma','professional_registration','specialty_certificate','profile_photo','other')",
    )


def downgrade() -> None:
    op.execute("UPDATE professional_documents SET document_type='other' WHERE document_type='profile_photo'")
    op.drop_constraint("ck_document_type", "professional_documents", type_="check")
    op.create_check_constraint(
        "ck_document_type", "professional_documents",
        "document_type IN ('diploma','professional_registration','specialty_certificate','other')",
    )
