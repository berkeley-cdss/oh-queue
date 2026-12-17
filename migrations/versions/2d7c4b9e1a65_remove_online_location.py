"""Each location says whether students give a call link, so the course's
Online location becomes an ordinary one

Online locations always asked students for a call link (or, at a location with
its own link, a breakout room), except the course's Online location while
students_set_online_link was off, when helpers used their own from Online
Setup. Each location now has that setting: on for every location, and for
Online what students_set_online_link said. Online keeps its name, visible as
online_active made it, and the two settings are deleted.

The course's Online location is its first location named Online, as the queue
found it. Staff could name others Online before the name was refused, and the
queue hid them: they keep their settings, and now appear on the Locations page.

Revision ID: 2d7c4b9e1a65
Revises: 163e9ffd3979
Create Date: 2026-12-16 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "2d7c4b9e1a65"
down_revision = "163e9ffd3979"
branch_labels = None
depends_on = None


def setting_is_on(key):
    """SQL for whether a location's course has the setting key on."""
    return f"""EXISTS (
        SELECT 1 FROM config_entries WHERE config_entries.course = location.course
        AND config_entries.key = '{key}' AND config_entries.value = 'true'
    )"""


# Each course's Online location: the first location named Online.
ONLINE_LOCATIONS = "SELECT MIN(id) FROM location WHERE name = 'Online' GROUP BY course"


def upgrade():
    with op.batch_alter_table("location") as batch:
        batch.add_column(sa.Column("asks_call_link", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.execute(f"""
        UPDATE location SET asks_call_link = {setting_is_on("students_set_online_link")},
        visible = {setting_is_on("online_active")}
        WHERE id IN ({ONLINE_LOCATIONS})
    """)
    op.execute("DELETE FROM config_entries WHERE key IN ('online_active', 'students_set_online_link')")


def downgrade():
    # The settings, from each course's Online location. Courses without one
    # get the defaults when they're next loaded.
    for key, column in [("online_active", "visible"), ("students_set_online_link", "asks_call_link")]:
        op.execute(f"""
            INSERT INTO config_entries (key, value, public, course)
            SELECT '{key}', CASE WHEN location.{column} THEN 'true' ELSE 'false' END, true, location.course
            FROM location WHERE location.id IN ({ONLINE_LOCATIONS})
        """)
    with op.batch_alter_table("location") as batch:
        batch.drop_column("asks_call_link")
