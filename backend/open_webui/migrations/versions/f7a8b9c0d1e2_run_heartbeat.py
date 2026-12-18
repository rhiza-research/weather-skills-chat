"""Add automation_run.heartbeat_at: when the server running a run last stamped it.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-12-15 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("automation_run", sa.Column("heartbeat_at", sa.BigInteger(), nullable=True))


def downgrade():
    op.drop_column("automation_run", "heartbeat_at")
