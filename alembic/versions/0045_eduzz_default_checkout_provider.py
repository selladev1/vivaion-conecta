"""Make Eduzz the database default for new checkout attempts."""
from alembic import op
import sqlalchemy as sa


revision = "0045_eduzz_default_checkout_provider"
down_revision = "0044_cpf_match_fingerprint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "commercial_checkout_attempts",
        "provider",
        existing_type=sa.String(length=32),
        server_default="eduzz",
    )


def downgrade() -> None:
    op.alter_column(
        "commercial_checkout_attempts",
        "provider",
        existing_type=sa.String(length=32),
        server_default="appmax",
    )
