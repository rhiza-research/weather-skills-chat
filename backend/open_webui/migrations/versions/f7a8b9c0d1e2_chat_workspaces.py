"""Add chat workspaces: named folders of files that chats and scheduled tasks attach to.

chat.workspace_id is the workspace whose folder holds the chat's files;
automation.workspace_id is the workspace a task's runs start in.
chat_workspace_share is who a workspace's owner shared it with by name, and
whether they read it or also write to it.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-12-09 00:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_workspace",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("address_id", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Text(), nullable=False),
        sa.Column("organization_access", sa.Text(), nullable=True),
        sa.Column("created_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger()),
    )
    op.create_index(
        "ix_chat_workspace_organization_id", "chat_workspace", ["organization_id"]
    )
    op.create_table(
        "chat_workspace_share",
        sa.Column("workspace_id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("access", sa.Text(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "ix_chat_workspace_share_user_id", "chat_workspace_share", ["user_id"]
    )
    op.add_column("chat", sa.Column("workspace_id", sa.Text(), nullable=True))
    op.create_index("ix_chat_workspace_id", "chat", ["workspace_id"])
    op.add_column("automation", sa.Column("workspace_id", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("automation", "workspace_id")
    op.drop_index("ix_chat_workspace_id", table_name="chat")
    op.drop_column("chat", "workspace_id")
    op.drop_index("ix_chat_workspace_share_user_id", table_name="chat_workspace_share")
    op.drop_table("chat_workspace_share")
    op.drop_index("ix_chat_workspace_organization_id", table_name="chat_workspace")
    op.drop_table("chat_workspace")
