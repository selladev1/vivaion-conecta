"""Keep correction requests distinct and preserve the reviewed content snapshot."""
from alembic import op

revision = "0005_review_changes_requested"
down_revision = "0004_conecta_course_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE profile_versions DROP CONSTRAINT profile_versions_status_check")
    op.execute("ALTER TABLE profile_versions ADD CONSTRAINT profile_versions_status_check CHECK (status IN ('draft','pending_review','changes_requested','approved','rejected'))")
    op.execute("ALTER TABLE review_decisions ADD COLUMN reviewed_content jsonb NOT NULL DEFAULT '{}'::jsonb")


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM profile_versions WHERE status='changes_requested') THEN
            RAISE EXCEPTION 'cannot downgrade while correction-requested versions exist';
          END IF;
        END $$
    """)
    op.execute("ALTER TABLE review_decisions DROP COLUMN reviewed_content")
    op.execute("ALTER TABLE profile_versions DROP CONSTRAINT profile_versions_status_check")
    op.execute("ALTER TABLE profile_versions ADD CONSTRAINT profile_versions_status_check CHECK (status IN ('draft','pending_review','approved','rejected'))")
