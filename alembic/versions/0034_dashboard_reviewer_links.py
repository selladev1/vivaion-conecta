"""Persist explicit Dashboard operator to Conecta reviewer links."""
from alembic import op

revision = "0034_dashboard_reviewer_links"
down_revision = "0033_paid_cycle_credit"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE dashboard_reviewer_links (
            dashboard_actor_id uuid PRIMARY KEY,
            conecta_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            linked_by_dashboard_actor_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_dashboard_reviewer_conecta_account UNIQUE (conecta_account_id)
        )
    """)
    op.execute("CREATE INDEX ix_dashboard_reviewer_links_updated ON dashboard_reviewer_links (updated_at)")


def downgrade():
    op.execute("DROP INDEX ix_dashboard_reviewer_links_updated")
    op.execute("DROP TABLE dashboard_reviewer_links")
