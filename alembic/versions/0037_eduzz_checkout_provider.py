"""Allow Eduzz attempts in the isolated commercial checkout ledger."""
from alembic import op
import sqlalchemy as sa

revision = "0037_eduzz_checkout_provider"
down_revision = "0036_mental_health_practices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0019 used an unnamed inline CHECK, whose PostgreSQL-generated name differs
    # from SQLAlchemy metadata. Drop either known form, then install one stable name.
    op.execute(
        "ALTER TABLE commercial_checkout_attempts "
        "DROP CONSTRAINT IF EXISTS commercial_checkout_attempts_provider_check"
    )
    op.execute(
        "ALTER TABLE commercial_checkout_attempts "
        "DROP CONSTRAINT IF EXISTS ck_checkout_attempt_provider"
    )
    op.create_check_constraint(
        "ck_checkout_attempt_provider",
        "commercial_checkout_attempts",
        "provider IN ('appmax','eduzz')",
    )


def downgrade() -> None:
    has_eduzz_attempts = op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM commercial_checkout_attempts WHERE provider = 'eduzz')"
    )).scalar_one()
    if has_eduzz_attempts:
        raise RuntimeError(
            "Eduzz checkout attempts exist; preserve their history and roll back application code first"
        )
    op.drop_constraint(
        "ck_checkout_attempt_provider",
        "commercial_checkout_attempts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_checkout_attempt_provider",
        "commercial_checkout_attempts",
        "provider = 'appmax'",
    )
