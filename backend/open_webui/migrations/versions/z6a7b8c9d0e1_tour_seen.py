"""Mark the welcome tour seen for existing accounts, so it starts only for new ones.

Revision ID: z6a7b8c9d0e1
Revises: y5z6a7b8c9d0
Create Date: 2026-12-02 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

from open_webui.internal.db import JSONField

revision = "z6a7b8c9d0e1"
down_revision = "y5z6a7b8c9d0"
branch_labels = None
depends_on = None

users = sa.table("user", sa.column("id", sa.Text()), sa.column("settings", JSONField()))


def upgrade():
    conn = op.get_bind()
    for user_id, settings in conn.execute(sa.select(users.c.id, users.c.settings)).all():
        settings = settings or {}
        settings["ui"] = {**(settings.get("ui") or {}), "tourSeen": True}
        conn.execute(users.update().where(users.c.id == user_id).values(settings=settings))


def downgrade():
    pass
