"""Store a pairwise-safe CPF matching fingerprint for Vivaion SSO."""
from alembic import op
import sqlalchemy as sa

revision = "0044_cpf_match_fingerprint"
down_revision = "0043_vivaion_backchannel_logout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("cpf_match_fingerprint", sa.String(length=64), nullable=True))
    op.create_unique_constraint("uq_accounts_cpf_match_fingerprint", "accounts", ["cpf_match_fingerprint"])


def downgrade() -> None:
    op.drop_constraint("uq_accounts_cpf_match_fingerprint", "accounts", type_="unique")
    op.drop_column("accounts", "cpf_match_fingerprint")
