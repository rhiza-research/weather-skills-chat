"""Make folders personal: add chat_folder and replace team folders.

A team folder was one folder every member of the organization saw. Folders are
now each user's own: "private" folders hold the user's own chats (chat.folder_id)
and "shared" folders hold chats others shared with them (a chat_folder row).

Each team folder becomes, for every member, a "shared" copy holding the chats in
it that the member does not own, and, when the member owns chats in it, a
"private" copy holding those. A copy is made only where it would hold a chat, so
an empty team folder is not copied. Nesting is kept. The team folders are then
deleted.

Downgrade drops chat_folder and the "shared" folders. It does not bring the
team folders back.

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-12-11 00:00:00.000000

"""

import time
import uuid
from collections import defaultdict

from alembic import op
import sqlalchemy as sa

revision = "e6f7a8b9c0d1"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None

folder = sa.table(
    "folder",
    sa.column("id", sa.Text()),
    sa.column("parent_id", sa.Text()),
    sa.column("user_id", sa.Text()),
    sa.column("organization_id", sa.Text()),
    sa.column("visibility", sa.Text()),
    sa.column("name", sa.Text()),
    sa.column("is_expanded", sa.Boolean()),
    sa.column("created_at", sa.BigInteger()),
    sa.column("updated_at", sa.BigInteger()),
)
chat = sa.table(
    "chat",
    sa.column("id", sa.Text()),
    sa.column("user_id", sa.Text()),
    sa.column("folder_id", sa.Text()),
    sa.column("visibility", sa.Text()),
)
member = sa.table(
    "organization_member",
    sa.column("organization_id", sa.Text()),
    sa.column("user_id", sa.Text()),
)
chat_folder = sa.table(
    "chat_folder",
    sa.column("user_id", sa.Text()),
    sa.column("chat_id", sa.Text()),
    sa.column("folder_id", sa.Text()),
    sa.column("created_at", sa.BigInteger()),
)


def upgrade():
    op.create_table(
        "chat_folder",
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("chat_id", sa.Text(), primary_key=True),
        sa.Column("folder_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=True),
    )
    op.create_index("ix_chat_folder_folder_id", "chat_folder", ["folder_id"])

    conn = op.get_bind()
    team = {
        row.id: row
        for row in conn.execute(
            sa.select(folder).where(folder.c.visibility == "organization")
        ).all()
    }
    if not team:
        return

    members = defaultdict(set)
    for row in conn.execute(
        sa.select(member.c.organization_id, member.c.user_id).where(
            member.c.organization_id.in_({f.organization_id for f in team.values()})
        )
    ).all():
        members[row.organization_id].add(row.user_id)

    now = int(time.time())
    copies: dict = {}

    def copy(folder_id: str, user_id: str, visibility: str) -> str:
        """The user's copy of a team folder, made with its parents on first use."""
        key = (folder_id, user_id, visibility)
        if key not in copies:
            source = team[folder_id]
            parent = (
                copy(source.parent_id, user_id, visibility)
                if source.parent_id in team
                else None
            )
            copies[key] = str(uuid.uuid4())
            conn.execute(
                folder.insert().values(
                    id=copies[key],
                    parent_id=parent,
                    user_id=user_id,
                    organization_id=source.organization_id,
                    visibility=visibility,
                    name=source.name,
                    is_expanded=source.is_expanded,
                    created_at=source.created_at,
                    updated_at=now,
                )
            )
        return copies[key]

    chats = conn.execute(
        sa.select(chat.c.id, chat.c.user_id, chat.c.visibility, chat.c.folder_id).where(
            chat.c.folder_id.in_(list(team))
        )
    ).all()
    for row in chats:
        source = team[row.folder_id]
        team_members = members[source.organization_id]
        # The owner keeps it in a folder of their own, if they are still a member.
        new_folder = (
            copy(row.folder_id, row.user_id, "private")
            if row.user_id in team_members
            else None
        )
        conn.execute(
            chat.update().where(chat.c.id == row.id).values(folder_id=new_folder)
        )
        if row.visibility != "organization":
            continue
        for user_id in team_members - {row.user_id}:
            conn.execute(
                chat_folder.insert().values(
                    user_id=user_id,
                    chat_id=row.id,
                    folder_id=copy(row.folder_id, user_id, "shared"),
                    created_at=now,
                )
            )

    conn.execute(folder.delete().where(folder.c.id.in_(list(team))))


def downgrade():
    op.execute("DELETE FROM folder WHERE visibility = 'shared'")
    op.drop_index("ix_chat_folder_folder_id", table_name="chat_folder")
    op.drop_table("chat_folder")
