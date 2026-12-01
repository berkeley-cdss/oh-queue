"""Fix links saved as https:///…

Links typed without a scheme, such as meet.google.com/abc, were saved as
https:///meet.google.com/abc. This removes the extra slash from the call and
doc links of users, tickets and groups, and from location links.

Revision ID: c4f8a2e61b97
Revises: 5b9e2c7d1f30
Create Date: 2026-11-30 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "c4f8a2e61b97"
down_revision = "5b9e2c7d1f30"
branch_labels = None
depends_on = None

BAD = "https:///"
COLUMNS = {
    "users": ["call_url", "doc_url"],
    "ticket": ["call_url", "doc_url"],
    "group": ["call_url", "doc_url"],
    "location": ["link"],
}


def upgrade():
    for table, names in COLUMNS.items():
        for name in names:
            column = sa.column(name, sa.String)
            op.execute(
                sa.table(table, column)
                .update()
                .where(column.like(BAD + "%"))
                .values({name: sa.literal("https://", sa.String) + sa.func.substr(column, len(BAD) + 1)})
            )


def downgrade():
    # The fixed links work as they are; there's nothing to undo.
    pass
