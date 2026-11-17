"""Snapshot the paid service period and retain failed payment attempts."""
from alembic import op
import sqlalchemy as sa

revision = "0028_payment_cycle_snapshots"
down_revision = "0027_referral_badges"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("commercial_payments", sa.Column("period_starts_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("commercial_payments", sa.Column("period_ends_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_commercial_payment_period", "commercial_payments",
        "period_ends_at IS NULL OR period_starts_at IS NULL OR period_ends_at > period_starts_at",
    )
    op.create_index(
        "ix_commercial_payment_subscription_period", "commercial_payments",
        ["subscription_id", "period_ends_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_commercial_payment_subscription_period", table_name="commercial_payments")
    op.drop_constraint("ck_commercial_payment_period", "commercial_payments", type_="check")
    op.drop_column("commercial_payments", "period_ends_at")
    op.drop_column("commercial_payments", "period_starts_at")
