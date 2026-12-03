"""Clear the welcome tour's seen mark that z6a7b8c9d0e1 set, so existing accounts get the tour too.

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
Create Date: 2026-12-03 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

from open_webui.internal.db import JSONField

revision = "f8a9b0c1d2e3"
down_revision = "e7f8a9b0c1d2"
branch_labels = None
depends_on = None

users = sa.table("user", sa.column("id", sa.Text()), sa.column("settings", JSONField()))


def upgrade():
    conn = op.get_bind()
    for user_id, settings in conn.execute(sa.select(users.c.id, users.c.settings)).all():
        ui = (settings or {}).get("ui") or {}
        if "tourSeen" not in ui:
            continue
        ui.pop("tourSeen")
        settings = {**settings, "ui": ui}
        conn.execute(users.update().where(users.c.id == user_id).values(settings=settings))


def downgrade():
    pass
