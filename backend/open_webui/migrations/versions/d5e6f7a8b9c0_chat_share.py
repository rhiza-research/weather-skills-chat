"""Share a chat with named people: add chat_share.

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-12-10 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = "d5e6f7a8b9c0"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_share",
        sa.Column("chat_id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("created_at", sa.BigInteger(), nullable=True),
    )
    op.create_index("ix_chat_share_user_id", "chat_share", ["user_id"])


def downgrade():
    op.drop_index("ix_chat_share_user_id", table_name="chat_share")
    op.drop_table("chat_share")
