"""Add users.pronouns, from Canvas at sign-in, as in sections' 0004_pronouns

Revision ID: 9d2f6a8c4e17
Revises: c4f8a2e61b97
Create Date: 2026-11-30 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "9d2f6a8c4e17"
down_revision = "c4f8a2e61b97"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("pronouns", sa.String(length=255), nullable=True))


def downgrade():
    with op.batch_alter_table("users") as batch:
        batch.drop_column("pronouns")
