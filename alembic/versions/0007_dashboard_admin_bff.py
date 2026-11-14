"""Support signed Dashboard operators with replay-safe administrative requests."""
from alembic import op

revision = "0007_dashboard_admin_bff"
down_revision = "0006_durable_email_outbox"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE review_decisions ALTER COLUMN reviewer_account_id DROP NOT NULL")
    op.execute("ALTER TABLE review_decisions ADD COLUMN reviewer_dashboard_actor_id varchar(160)")
    op.execute("ALTER TABLE review_decisions DROP CONSTRAINT review_decisions_reviewer_role_check")
    op.execute("ALTER TABLE review_decisions ADD CONSTRAINT ck_review_human_role CHECK (reviewer_role IN ('reviewer','admin','dashboard_admin','dashboard_reviewer'))")
    op.execute("ALTER TABLE review_decisions ADD CONSTRAINT ck_review_actor_source CHECK ((reviewer_account_id IS NULL) <> (reviewer_dashboard_actor_id IS NULL))")
    op.execute("""
        CREATE TABLE dashboard_admin_requests (
            request_id varchar(64) PRIMARY KEY,
            actor_id varchar(160) NOT NULL,
            permission varchar(80) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_dashboard_admin_requests_created_at ON dashboard_admin_requests (created_at)")


def downgrade():
    op.execute("DROP TABLE dashboard_admin_requests")
    op.execute("ALTER TABLE review_decisions DROP CONSTRAINT ck_review_actor_source")
    op.execute("ALTER TABLE review_decisions DROP CONSTRAINT review_decisions_reviewer_role_check")
    op.execute("ALTER TABLE review_decisions ADD CONSTRAINT ck_review_human_role CHECK (reviewer_role IN ('reviewer','admin'))")
    op.execute("DELETE FROM review_decisions WHERE reviewer_account_id IS NULL")
    op.execute("ALTER TABLE review_decisions ALTER COLUMN reviewer_account_id SET NOT NULL")
    op.execute("ALTER TABLE review_decisions DROP COLUMN reviewer_dashboard_actor_id")
