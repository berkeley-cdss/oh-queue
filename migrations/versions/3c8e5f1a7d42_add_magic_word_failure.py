"""Add magic_word_failure, the wrong magic words each person typed in a course
in the last 15 minutes, so the limit on them holds across server instances

Revision ID: 3c8e5f1a7d42
Revises: b7e4d1a9c3f2
Create Date: 2026-12-02 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "3c8e5f1a7d42"
down_revision = "b7e4d1a9c3f2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "magic_word_failure",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course", sa.String(length=255), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("time", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_magic_word_failure_course_user_id_time", "magic_word_failure", ["course", "user_id", "time"])
    op.create_index("ix_magic_word_failure_time", "magic_word_failure", ["time"])


def downgrade():
    op.drop_table("magic_word_failure")
