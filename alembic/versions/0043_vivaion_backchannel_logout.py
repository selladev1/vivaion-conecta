"""Persist idempotent Vivaion back-channel logout events."""
from alembic import op
import sqlalchemy as sa

revision = "0043_vivaion_backchannel_logout"
down_revision = "0042_eduzz_contract_cancellation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vivaion_logout_events",
        sa.Column("jti_sha256", sa.String(length=64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_vivaion_logout_events_expires_at", "vivaion_logout_events", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_vivaion_logout_events_expires_at", table_name="vivaion_logout_events")
    op.drop_table("vivaion_logout_events")
