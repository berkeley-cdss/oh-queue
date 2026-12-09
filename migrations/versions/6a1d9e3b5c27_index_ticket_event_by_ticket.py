"""Index ticket_event by ticket and event type, for who resolved a ticket:
the table gets a row for every action, so that lookup scanned more of it
over time

The index ends with id, since the lookup takes each ticket's last resolve
event by ID. It's built in the migration's transaction, which holds off
writes to ticket_event while it's built: a second or so at the table's size.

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
    op.create_index(NAME, "ticket_event", ["ticket_id", "event_type", "id"])


def downgrade():
    op.drop_index(NAME, table_name="ticket_event")
