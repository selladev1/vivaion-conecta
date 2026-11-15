"""Add durable benefit-driven subscription synchronization queue."""
from alembic import op
import sqlalchemy as sa

revision = "0021_subscription_ops"
down_revision = "0020_professional_docs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("commercial_subscriptions", sa.Column("benefit_pause_active", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("commercial_subscriptions", sa.Column("benefit_pause_until", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "commercial_subscription_operations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("operation_key", sa.String(length=160), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("desired_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_error_code", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("action IN ('pause','activate')", name="ck_subscription_operation_action"),
        sa.CheckConstraint("status IN ('queued','processing','retry','completed','review','superseded')", name="ck_subscription_operation_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_subscription_operation_attempts"),
        sa.ForeignKeyConstraint(["subscription_id"], ["commercial_subscriptions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("operation_key"),
    )
    op.create_index("ix_subscription_operation_due", "commercial_subscription_operations", ["status", "next_attempt_at", "created_at"])
    op.create_index("ix_subscription_operation_target", "commercial_subscription_operations", ["subscription_id", "status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_subscription_operation_target", table_name="commercial_subscription_operations")
    op.drop_index("ix_subscription_operation_due", table_name="commercial_subscription_operations")
    op.drop_table("commercial_subscription_operations")
    op.drop_column("commercial_subscriptions", "benefit_pause_until")
    op.drop_column("commercial_subscriptions", "benefit_pause_active")
