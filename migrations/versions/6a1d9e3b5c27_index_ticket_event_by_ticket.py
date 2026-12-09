"""Index ticket_event by ticket and event type, for who resolved a ticket:
the table gets a row for every action, so that lookup scanned more of it
over time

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


def upgrade():
    op.create_index(
        "ix_ticket_event_ticket_id_event_type",
        "ticket_event",
        ["ticket_id", "event_type"],
    )


def downgrade():
    op.drop_index("ix_ticket_event_ticket_id_event_type", table_name="ticket_event")
