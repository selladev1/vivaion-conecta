"""Bounded, distinct Eduzz trial access without paid invoices, one trial per account."""
from alembic import op
import sqlalchemy as sa

revision = '0046_eduzz_trial_access'
down_revision = '0045_eduzz_default_provider'
branch_labels = None
depends_on = None

TRIAL_INDEX = 'uq_commercial_subscription_one_trial_per_account'


STATUS_CHECKS_SQL = sa.text(
    "SELECT c.conname FROM pg_constraint c JOIN pg_attribute a "
    "ON a.attrelid = c.conrelid AND a.attname = 'status' "
    "WHERE c.conrelid = CAST(:table AS regclass) AND c.contype = 'c' AND c.conkey = ARRAY[a.attnum]")


def constraints(trial):
    subscription = "'pending','active','paused','past_due','canceled','suspended','expired','review'"
    entitlement = "'subscription_active','exemption_active','payment_pending','expired','revoked'"
    bind = op.get_bind()
    for table, name, values in [
        ('commercial_subscriptions', 'ck_commercial_subscription_status', subscription),
        ('commercial_entitlements', 'ck_entitlement_status', entitlement),
    ]:
        condition = 'status IN (' + values + (",'trialing'" if trial else '') + ')'
        if bind.dialect.name == 'postgresql':
            # 0001/0017 created these checks inline, so PostgreSQL named them
            # <table>_status_check; metadata-built schemas use ck_*. Replace every
            # check on the status column alone, whatever its name.
            for existing in bind.execute(STATUS_CHECKS_SQL, {'table': table}).scalars().all():
                op.drop_constraint(existing, table, type_='check')
            op.create_check_constraint(name, table, condition)
        else:
            with op.batch_alter_table(table) as batch:
                batch.drop_constraint(name, type_='check')
                batch.create_check_constraint(name, condition)


def upgrade():
    # Idempotent: a downgrade keeps the column and index, so a re-upgrade reuses them.
    constraints(True)
    inspector = sa.inspect(op.get_bind())
    if 'trial_started_at' not in {column['name'] for column in inspector.get_columns('commercial_subscriptions')}:
        with op.batch_alter_table('commercial_subscriptions') as batch:
            batch.add_column(sa.Column('trial_started_at', sa.DateTime(timezone=True), nullable=True))
    inspector = sa.inspect(op.get_bind())
    if TRIAL_INDEX not in {index['name'] for index in inspector.get_indexes('commercial_subscriptions')}:
        op.create_index(TRIAL_INDEX, 'commercial_subscriptions', ['account_id'], unique=True,
                        postgresql_where=sa.text('trial_started_at IS NOT NULL'),
                        sqlite_where=sa.text('trial_started_at IS NOT NULL'))


def downgrade():
    # Non-destructive: trial_started_at and its index stay. The predecessor ignores
    # them (nullable, never written by it), and keeping the marker preserves
    # one-trial-per-account across a re-upgrade. Only the status value the
    # predecessor cannot represent is reverted.
    op.execute("UPDATE commercial_entitlements SET status='expired' WHERE status='trialing'")
    op.execute("UPDATE commercial_subscriptions SET status='expired' WHERE status='trialing'")
    constraints(False)
