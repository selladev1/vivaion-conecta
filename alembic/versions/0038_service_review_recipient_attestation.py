"""Require a recipient attestation before service review approval."""
from alembic import op
import sqlalchemy as sa

revision = "0038_service_review_recipient_attestation"
down_revision = "0037_eduzz_checkout_provider"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "service_reviews",
        sa.Column("service_recipient_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("service_reviews", "service_recipient_confirmed")
