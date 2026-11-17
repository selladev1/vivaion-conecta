"""Persist Student course identity and public topic tags for badge reconciliation."""
from alembic import op
import sqlalchemy as sa

revision = "0029_student_completion_topics"
down_revision = "0028_payment_cycle_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("student_course_completions", sa.Column("student_course_id", sa.Uuid(), nullable=True))
    op.add_column("student_course_completions", sa.Column("search_topics", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.create_index("ix_student_course_completion_course", "student_course_completions", ["student_course_id"])


def downgrade() -> None:
    op.drop_index("ix_student_course_completion_course", table_name="student_course_completions")
    op.drop_column("student_course_completions", "search_topics")
    op.drop_column("student_course_completions", "student_course_id")
