"""Support signed Dashboard operators with replay-safe administrative requests."""
from alembic import op
import sqlalchemy as sa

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
    # A schema rollback must never erase human review decisions or their actor.
    # With Dashboard decisions present, roll back application code separately
    # and keep the compatible schema until an audited data plan is approved.
    incompatible = op.get_bind().execute(sa.text(
        "SELECT 1 FROM review_decisions WHERE reviewer_account_id IS NULL "
        "OR reviewer_role NOT IN ('reviewer','admin') LIMIT 1"
    )).first()
    if incompatible is not None:
        raise RuntimeError(
            "Cannot downgrade 0007 without deleting Dashboard review history; "
            "preserve the schema and use an application rollback."
        )
    op.execute("DROP TABLE dashboard_admin_requests")
    op.execute("ALTER TABLE review_decisions DROP CONSTRAINT ck_review_actor_source")
    op.execute("ALTER TABLE review_decisions DROP CONSTRAINT ck_review_human_role")
    op.execute("ALTER TABLE review_decisions ADD CONSTRAINT review_decisions_reviewer_role_check CHECK (reviewer_role IN ('reviewer','admin'))")
    op.execute("ALTER TABLE review_decisions ALTER COLUMN reviewer_account_id SET NOT NULL")
    op.execute("ALTER TABLE review_decisions DROP COLUMN reviewer_dashboard_actor_id")
