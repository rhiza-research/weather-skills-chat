"""Add automation.timezone, the time zone a scheduled task's schedule runs in.

Tasks without one run in UTC.

Revision ID: x4y5z6a7b8c9
Revises: w3x4y5z6a7b8
Create Date: 2026-12-01 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = "x4y5z6a7b8c9"
down_revision = "w3x4y5z6a7b8"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("automation", sa.Column("timezone", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("automation", "timezone")
