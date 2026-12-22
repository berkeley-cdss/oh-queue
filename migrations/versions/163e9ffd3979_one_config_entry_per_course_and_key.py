"""One config entry per course and key, so two first page loads of a new course
at once can't both add its default settings

Each course keeps its newest row for each key. Two page loads at once add the
same default, so either would do. But scripts/merge.py (since deleted), which copied
courses from the old queue, added their settings without looking for rows the course
already had: a course given its defaults first has the default as its older row
and its own setting as its newer one.

Revision ID: 163e9ffd3979
Revises: 6a1d9e3b5c27
Create Date: 2026-12-08 00:00:00.000000
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "163e9ffd3979"
down_revision = "6a1d9e3b5c27"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DELETE FROM config_entries WHERE id IN (
            SELECT older.id FROM config_entries older JOIN config_entries newer
            ON older.course = newer.course AND older.key = newer.key AND older.id < newer.id
        )
    """)
    # Batch mode, so SQLite (which can't add a constraint to a table) copies the table.
    with op.batch_alter_table("config_entries") as batch:
        batch.create_unique_constraint("uq_config_entries_course_key", ["course", "key"])


def downgrade():
    with op.batch_alter_table("config_entries") as batch:
        batch.drop_constraint("uq_config_entries_course_key", type_="unique")
