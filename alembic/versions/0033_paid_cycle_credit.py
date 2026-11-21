"""Freeze unused paid recurring time before Student pause; auditable, non-destructive.

No backfill guesses paid time for existing subscriptions. Previously paused cycles
require explicit review with provider evidence and a documented reconciliation.
"""
from alembic import op
import sqlalchemy as sa

revision = "0033_paid_cycle_credit"
down_revision = "0032_public_profile_photo"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paid_cycle_credits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("commercial_subscriptions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payment_id", sa.Uuid(), sa.ForeignKey("commercial_payments.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("source_period_starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_period_ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("original_seconds", sa.BigInteger(), nullable=False),
        sa.Column("remaining_seconds", sa.BigInteger(), nullable=False),
        sa.Column("consumed_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("release_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="held"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("original_seconds > 0 AND remaining_seconds >= 0 AND consumed_seconds >= 0", name="ck_paid_cycle_credit_seconds"),
        sa.CheckConstraint("source_period_ends_at > source_period_starts_at", name="ck_paid_cycle_credit_period"),
        sa.CheckConstraint("state IN ('held','consuming','consumed','void','review')", name="ck_paid_cycle_credit_state"),
    )
    op.create_index("ix_paid_cycle_credit_subscription", "paid_cycle_credits", ["subscription_id", "state", "release_at"])
    op.create_table(
        "paid_cycle_credit_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("credit_id", sa.Uuid(), sa.ForeignKey("paid_cycle_credits.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_key", sa.String(180), nullable=False, unique=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("previous_seconds", sa.BigInteger(), nullable=False),
        sa.Column("remaining_seconds", sa.BigInteger(), nullable=False),
        sa.Column("old_release_at", sa.DateTime(timezone=True)),
        sa.Column("new_release_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(120), nullable=False),
        sa.CheckConstraint("previous_seconds >= 0 AND remaining_seconds >= 0", name="ck_paid_cycle_event_seconds"),
    )
    op.create_index("ix_paid_cycle_event_credit_time", "paid_cycle_credit_events", ["credit_id", "occurred_at"])
    # PostgreSQL prevents mutation/deletion of the append-only evidence.
    op.execute("""CREATE FUNCTION prevent_paid_credit_event_change() RETURNS trigger
      LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'paid credit events are append-only'; END; $$""")
    op.execute("""CREATE TRIGGER paid_credit_event_immutable BEFORE UPDATE OR DELETE
      ON paid_cycle_credit_events FOR EACH ROW EXECUTE FUNCTION prevent_paid_credit_event_change()""")


def downgrade():
    # Never silently discard ledger entries, even after a paid credit has been consumed.
    if op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM paid_cycle_credits)")).scalar_one():
        raise RuntimeError("Paid credit history exists: preserve ledger and use application rollback")
    op.execute("DROP TRIGGER paid_credit_event_immutable ON paid_cycle_credit_events")
    op.execute("DROP FUNCTION prevent_paid_credit_event_change()")
    op.drop_index("ix_paid_cycle_event_credit_time", table_name="paid_cycle_credit_events")
    op.drop_table("paid_cycle_credit_events")
    op.drop_index("ix_paid_cycle_credit_subscription", table_name="paid_cycle_credits")
    op.drop_table("paid_cycle_credits")
