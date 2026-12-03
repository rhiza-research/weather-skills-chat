"""Add automation.timezone, the time zone a scheduled task's schedule runs in.

Tasks without one run in UTC.

Revision ID: e7f8a9b0c1d2
Revises: z6a7b8c9d0e1
Create Date: 2026-12-01 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = "e7f8a9b0c1d2"
down_revision = "z6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("automation", sa.Column("timezone", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("automation", "timezone")
