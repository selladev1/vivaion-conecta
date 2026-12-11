"""Bounded, distinct Eduzz trial access without paid invoices."""
from alembic import op

revision = '0046_eduzz_trial_access'
down_revision = '0045_eduzz_default_provider'
branch_labels = None
depends_on = None


def constraints(trial):
    subscription = "'pending','active','paused','past_due','canceled','suspended','expired','review'"
    entitlement = "'subscription_active','exemption_active','payment_pending','expired','revoked'"
    for table, name, values in [
        ('commercial_subscriptions', 'ck_commercial_subscription_status', subscription),
        ('commercial_entitlements', 'ck_entitlement_status', entitlement),
    ]:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(name, type_='check')
            batch.create_check_constraint(name, 'status IN (' + values + (",'trialing'" if trial else '') + ')')


def upgrade():
    constraints(True)


def downgrade():
    # Old code cannot represent trial grants. Expire only these new states.
    op.execute("UPDATE commercial_entitlements SET status='expired' WHERE status='trialing'")
    op.execute("UPDATE commercial_subscriptions SET status='expired' WHERE status='trialing'")
    constraints(False)
