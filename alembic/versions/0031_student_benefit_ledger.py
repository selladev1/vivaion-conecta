"""Add append-only Student benefit adjustment ledger."""
import calendar
from datetime import datetime, timedelta
import uuid

from alembic import op
import sqlalchemy as sa

revision = "0031_student_benefit_ledger"
down_revision = "0030_prof_catalog_legal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "student_benefit_ledger_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("source_reference", sa.String(length=64), nullable=False),
        sa.Column("provider_event_id", sa.String(length=160), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("source_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("product_type", sa.String(length=32), nullable=False),
        sa.Column("benefit_months", sa.Integer(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("previous_fraction", sa.Numeric(precision=6, scale=5), nullable=True),
        sa.Column("new_fraction", sa.Numeric(precision=6, scale=5), nullable=False),
        sa.Column("consumed_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("duration_delta_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("effective_duration_seconds", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("details", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.CheckConstraint("action IN ('grant','partial_refund','revocation','compensation')", name="ck_student_benefit_ledger_action"),
        sa.CheckConstraint("benefit_months > 0", name="ck_student_benefit_ledger_months"),
        sa.CheckConstraint("consumed_seconds >= 0 AND effective_duration_seconds >= 0", name="ck_student_benefit_ledger_durations"),
        sa.CheckConstraint("new_fraction >= 0 AND new_fraction <= 1", name="ck_student_benefit_ledger_fraction"),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider_event_id", name="uq_student_benefit_ledger_event"),
    )
    op.create_index(
        "ix_student_benefit_ledger_account_source",
        "student_benefit_ledger_entries",
        ["account_id", "source_reference", "recorded_at"],
    )

    # Preserve the already-consumed portion of legacy revoked purchases. These
    # rows no longer have provider events linked to each purchase in the ledger,
    # so reconstruct their stacked start times from the immutable release dates
    # and the latest source change stored on each benefit row.
    bind = op.get_bind()
    benefits = bind.execute(sa.text(
        "SELECT id, account_id, source_reference, product_type, status, benefit_months, "
        "rule_version, benefit_fraction, access_released_at, source_changed_at "
        "FROM student_product_benefits WHERE provider='vivaion_student' "
        "ORDER BY account_id, access_released_at, benefit_months DESC, source_reference"
    )).mappings().all()

    def add_calendar_months(value: datetime, months: int) -> datetime:
        month_index = value.month - 1 + months
        year = value.year + month_index // 12
        month = month_index % 12 + 1
        day = min(value.day, calendar.monthrange(year, month)[1])
        return value.replace(year=year, month=month, day=day)

    expires_by_account: dict[uuid.UUID, datetime] = {}
    for benefit in benefits:
        account_id = benefit["account_id"]
        released_at = benefit["access_released_at"]
        base = max(released_at, expires_by_account.get(account_id, released_at))
        full_end = add_calendar_months(base, benefit["benefit_months"])
        calendar_seconds = max(0, int((full_end - base).total_seconds()))
        fraction = float(benefit["benefit_fraction"])
        gross_seconds = max(0, int(calendar_seconds * fraction))
        effective_seconds = gross_seconds
        if benefit["status"] == "revoked":
            source_changed_at = benefit["source_changed_at"]
            effective_seconds = min(gross_seconds, max(0, int((source_changed_at - base).total_seconds())))
            bind.execute(sa.text(
                "INSERT INTO student_benefit_ledger_entries "
                "(id, account_id, source_reference, provider_event_id, action, source_changed_at, "
                "product_type, benefit_months, rule_version, previous_fraction, new_fraction, "
                "consumed_seconds, duration_delta_seconds, effective_duration_seconds, details) "
                "VALUES (:id, :account_id, :source_reference, :provider_event_id, 'revocation', "
                ":source_changed_at, :product_type, :benefit_months, :rule_version, :previous_fraction, "
                "0, :consumed_seconds, :duration_delta_seconds, :effective_duration_seconds, :details)"
            ).bindparams(sa.bindparam("details", type_=sa.JSON)), {
                "id": uuid.uuid4(), "account_id": account_id,
                "source_reference": benefit["source_reference"],
                "provider_event_id": f"legacy-reversal:{benefit['id']}",
                "source_changed_at": source_changed_at,
                "product_type": benefit["product_type"],
                "benefit_months": benefit["benefit_months"],
                "rule_version": benefit["rule_version"],
                "previous_fraction": benefit["benefit_fraction"],
                "consumed_seconds": effective_seconds,
                "duration_delta_seconds": effective_seconds - gross_seconds,
                "effective_duration_seconds": effective_seconds,
                "details": {"legacy_reconstructed": True},
            })
        expires_by_account[account_id] = base + timedelta(seconds=effective_seconds)


def downgrade() -> None:
    op.drop_index("ix_student_benefit_ledger_account_source", table_name="student_benefit_ledger_entries")
    op.drop_table("student_benefit_ledger_entries")
