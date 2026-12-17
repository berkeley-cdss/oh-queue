"""Each location says whether students give a call link, so the course's
Online location becomes an ordinary one

Online locations always asked students for a call link (or, at a location with
its own link, a breakout room), except the course's Online location while
students_set_online_link was off, when helpers used their own from Online
Setup. Each location now has that setting: on for every location, and for
Online what students_set_online_link said. Online keeps its name, visible as
online_active made it.

The two settings stay, unread: the release before this one keeps serving
while it deploys, and would add them back as off, hiding Online. A later
migration can delete them.

The course's Online location is its first location named exactly Online, as
the queue found it on Postgres, or else its first named Online ignoring case
and trailing spaces, as the queue found it on MySQL. (On Postgres, finding
none, the queue made one named exactly Online, which is the one in use.) It's
named exactly Online, so the release before this one finds it while this one
deploys rather than making another.

Staff could name others Online before the name was refused, and the queue hid
them from everyone, as it compared names: they're hidden, and now appear on
the Locations page. Where the course has a location named exactly Online,
only others named exactly so were hidden, as on Postgres; where it doesn't,
its data is from MySQL, which hid every other location named Online ignoring
case and trailing spaces. Those named exactly Online are renamed Online
(duplicate), since the release before this one would find any of them, in no
particular order, as Online.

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

SETTINGS = [("online_active", "visible"), ("students_set_online_link", "asks_call_link")]
NAMED_ONLINE = "LOWER(RTRIM(name)) = 'online'"
# Each course's Online location: its first named exactly Online, or else its first named Online.
ONLINE_LOCATIONS = f"""
    SELECT COALESCE(MIN(CASE WHEN name = 'Online' THEN id END), MIN(id))
    FROM location WHERE {NAMED_ONLINE} GROUP BY course
"""


def setting_is_on(key):
    """SQL for whether a location's course has the setting key on."""
    return f"""EXISTS (
        SELECT 1 FROM config_entries WHERE config_entries.course = location.course
        AND config_entries.key = '{key}' AND config_entries.value = 'true'
    )"""


def upgrade():
    with op.batch_alter_table("location") as batch:
        batch.add_column(sa.Column("asks_call_link", sa.Boolean(), nullable=False, server_default=sa.true()))
    # Before Online is renamed, which would change what the queue hid.
    op.execute(f"""
        UPDATE location SET visible = false
        WHERE {NAMED_ONLINE} AND id NOT IN ({ONLINE_LOCATIONS}) AND (name = 'Online' OR NOT EXISTS (
            SELECT 1 FROM location exact WHERE exact.course = location.course AND exact.name = 'Online'
        ))
    """)
    op.execute(f"UPDATE location SET name = 'Online (duplicate)' WHERE name = 'Online' AND id NOT IN ({ONLINE_LOCATIONS})")
    op.execute(f"""
        UPDATE location SET name = 'Online', asks_call_link = {setting_is_on("students_set_online_link")},
        visible = {setting_is_on("online_active")}
        WHERE id IN ({ONLINE_LOCATIONS})
    """)


def downgrade():
    # The settings, from each course's Online location. Courses without one
    # keep theirs, or get the defaults when they're next loaded.
    for key, column in SETTINGS:
        value = f"CASE WHEN location.{column} THEN 'true' ELSE 'false' END"
        op.execute(f"""
            UPDATE config_entries SET value = (
                SELECT {value} FROM location
                WHERE location.id IN ({ONLINE_LOCATIONS}) AND location.course = config_entries.course
            )
            WHERE key = '{key}' AND course IN (SELECT course FROM location WHERE id IN ({ONLINE_LOCATIONS}))
        """)
        op.execute(f"""
            INSERT INTO config_entries (key, value, public, course)
            SELECT '{key}', {value}, true, location.course FROM location
            WHERE location.id IN ({ONLINE_LOCATIONS}) AND NOT EXISTS (
                SELECT 1 FROM config_entries
                WHERE config_entries.course = location.course AND config_entries.key = '{key}'
            )
        """)
    with op.batch_alter_table("location") as batch:
        batch.drop_column("asks_call_link")
