"""Allow explicit cancellation operations for Eduzz contracts."""
from alembic import op

revision = "0042_eduzz_contract_cancellation"
down_revision = "0041_profile_document_reuse"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_subscription_operation_action", "commercial_subscription_operations", type_="check")
    op.create_check_constraint(
        "ck_subscription_operation_action", "commercial_subscription_operations",
        "action IN ('pause','activate','cancel')",
    )


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM commercial_subscription_operations WHERE action = 'cancel') THEN
            RAISE EXCEPTION 'cannot downgrade while Eduzz cancellation operations exist';
          END IF;
        END $$
    """)
    op.drop_constraint("ck_subscription_operation_action", "commercial_subscription_operations", type_="check")
    op.create_check_constraint(
        "ck_subscription_operation_action", "commercial_subscription_operations",
        "action IN ('pause','activate')",
    )
