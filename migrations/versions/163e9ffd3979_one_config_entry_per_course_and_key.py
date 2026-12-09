"""One config entry per course and key, so two first page loads of a new course
at once can't both add its default settings

A course with two rows for a setting can't have it changed (update_config looks
it up with .one()), so the copies all still hold the default: each course keeps
its oldest row for each key.

Revision ID: 163e9ffd3979
Revises: 3c8e5f1a7d42
Create Date: 2026-12-08 00:00:00.000000
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "163e9ffd3979"
down_revision = "3c8e5f1a7d42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DELETE FROM config_entries WHERE id IN (
            SELECT newer.id FROM config_entries newer JOIN config_entries older
            ON newer.course = older.course AND newer.key = older.key AND older.id < newer.id
        )
    """)
    # Batch mode, so SQLite (which can't add a constraint to a table) copies the table.
    with op.batch_alter_table("config_entries") as batch:
        batch.create_unique_constraint("uq_config_entries_course_key", ["course", "key"])


def downgrade():
    with op.batch_alter_table("config_entries") as batch:
        batch.drop_constraint("uq_config_entries_course_key", type_="unique")
