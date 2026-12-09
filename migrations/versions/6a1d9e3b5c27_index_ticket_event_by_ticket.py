"""Index ticket_event by ticket and event type, for who resolved a ticket:
the table gets a row for every action, so that lookup scanned more of it
over time

The index ends with id, since the lookup takes each ticket's last resolve
event by ID: it reads only the index. On Postgres it's built concurrently,
so ticket actions, which each add a row, don't wait for the build.

Revision ID: 6a1d9e3b5c27
Revises: 3c8e5f1a7d42
Create Date: 2026-12-08 00:00:00.000000
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "6a1d9e3b5c27"
down_revision = "3c8e5f1a7d42"
branch_labels = None
depends_on = None

NAME = "ix_ticket_event_ticket_id_event_type_id"


def upgrade():
    # CREATE INDEX CONCURRENTLY can't run in a transaction, so this commits
    # the migration's (env.py's lock still keeps other instances out). One that
    # failed or was stopped leaves an invalid index behind, which this drops,
    # so starting again builds it again rather than failing on its name.
    with op.get_context().autocommit_block():
        op.drop_index(NAME, table_name="ticket_event", if_exists=True, postgresql_concurrently=True)
        op.create_index(
            NAME,
            "ticket_event",
            ["ticket_id", "event_type", "id"],
            postgresql_concurrently=True,
        )


def downgrade():
    with op.get_context().autocommit_block():
        op.drop_index(NAME, table_name="ticket_event", postgresql_concurrently=True)
