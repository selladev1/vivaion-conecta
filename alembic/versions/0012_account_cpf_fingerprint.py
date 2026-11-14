"""Store only a keyed CPF fingerprint for secure Student account linking."""
from alembic import op

revision = "0012_account_cpf_fingerprint"
down_revision = "0011_referral_tracking"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE accounts ADD COLUMN cpf_fingerprint varchar(64)")
    op.execute("ALTER TABLE accounts ADD CONSTRAINT ck_accounts_cpf_fingerprint CHECK (cpf_fingerprint IS NULL OR cpf_fingerprint ~ '^[a-f0-9]{64}$')")
    op.execute("CREATE UNIQUE INDEX ux_accounts_cpf_fingerprint ON accounts (cpf_fingerprint) WHERE cpf_fingerprint IS NOT NULL")


def downgrade():
    op.execute("DROP INDEX ux_accounts_cpf_fingerprint")
    op.execute("ALTER TABLE accounts DROP CONSTRAINT ck_accounts_cpf_fingerprint")
    op.execute("ALTER TABLE accounts DROP COLUMN cpf_fingerprint")
