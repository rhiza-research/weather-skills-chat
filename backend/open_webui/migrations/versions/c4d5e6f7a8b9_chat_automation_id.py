"""Mark chats that a scheduled-task run made.

The sidebar lists them under their task instead of in the chat list. Existing
run chats are marked from the run history.

Revision ID: c4d5e6f7a8b9
Revises: a9b0c1d2e3f4
Create Date: 2026-12-08 00:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "c4d5e6f7a8b9"
down_revision = "a9b0c1d2e3f4"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat", sa.Column("automation_id", sa.Text(), nullable=True))
    op.execute(
        """
        UPDATE chat SET automation_id = (
            SELECT automation_run.automation_id FROM automation_run
            WHERE automation_run.chat_id = chat.id
            LIMIT 1
        )
        WHERE id IN (
            SELECT chat_id FROM automation_run WHERE chat_id IS NOT NULL
        )
        """
    )


def downgrade():
    op.drop_column("chat", "automation_id")
