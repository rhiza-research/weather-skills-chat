"""Index scheduled-task runs by chat.

The sidebar chat list leaves out chats that a run created, and deleting a chat
clears it from its run; both look runs up by chat.

Revision ID: c4d5e6f7a8b9
Revises: a9b0c1d2e3f4
Create Date: 2026-12-08 00:00:00.000000

"""

from alembic import op

revision = "c4d5e6f7a8b9"
down_revision = "a9b0c1d2e3f4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_automation_run_chat_id", "automation_run", ["chat_id"])


def downgrade():
    op.drop_index("ix_automation_run_chat_id", table_name="automation_run")
