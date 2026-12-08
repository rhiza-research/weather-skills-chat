"""Pin chats per user: move chat.pinned into chat_pin.

A pin used to be a flag on the chat, so only the owner could set it and it
showed for every member of an organization the chat was shared with. Each
existing pin becomes the owner's pin.

Revision ID: b0c1d2e3f4a5
Revises: a9b0c1d2e3f4
Create Date: 2026-12-08 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = "b0c1d2e3f4a5"
down_revision = "a9b0c1d2e3f4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_pin",
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("chat_id", sa.Text(), primary_key=True),
        sa.Column("created_at", sa.BigInteger(), nullable=True),
    )
    op.create_index("ix_chat_pin_chat_id", "chat_pin", ["chat_id"])
    op.execute(
        "INSERT INTO chat_pin (user_id, chat_id, created_at) "
        "SELECT user_id, id, updated_at FROM chat WHERE pinned = true"
    )
    with op.batch_alter_table("chat") as batch:
        batch.drop_column("pinned")


def downgrade():
    with op.batch_alter_table("chat") as batch:
        batch.add_column(sa.Column("pinned", sa.Boolean(), nullable=True))
    op.execute(
        "UPDATE chat SET pinned = true WHERE EXISTS (SELECT 1 FROM chat_pin "
        "WHERE chat_pin.chat_id = chat.id AND chat_pin.user_id = chat.user_id)"
    )
    op.drop_index("ix_chat_pin_chat_id", table_name="chat_pin")
    op.drop_table("chat_pin")
