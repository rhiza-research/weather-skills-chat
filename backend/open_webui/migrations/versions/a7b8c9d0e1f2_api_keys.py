"""Move API keys to their own table, stored only as salted hashes.

Each user's existing key becomes a full-access key that expires 365 days
after this migration, and the plain-text user.api_key column is dropped.

Revision ID: a7b8c9d0e1f2
Revises: z6a7b8c9d0e1
Create Date: 2026-12-02 00:00:00.000000

"""

import hashlib
import json
import secrets
import time
import uuid

from alembic import op
import sqlalchemy as sa

revision = "a7b8c9d0e1f2"
down_revision = "z6a7b8c9d0e1"
branch_labels = None
depends_on = None

TTL_SECONDS = 365 * 24 * 60 * 60


def upgrade():
    op.create_table(
        "api_key",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("prefix", sa.Text(), nullable=False),
        sa.Column("salt", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_api_key_user_id", "api_key", ["user_id"])
    op.create_index("ix_api_key_prefix", "api_key", ["prefix"])

    # Same hashing as open_webui.models.api_keys, copied so later changes
    # there don't change what this migration wrote.
    conn = op.get_bind()
    now = int(time.time())
    keys = sa.table(
        "api_key",
        *(
            sa.column(c)
            for c in (
                "id",
                "user_id",
                "name",
                "prefix",
                "salt",
                "key_hash",
                "scopes",
                "expires_at",
                "created_at",
            )
        ),
    )
    users = conn.execute(
        sa.text('SELECT id, api_key FROM "user" WHERE api_key IS NOT NULL')
    ).all()
    for user_id, key in users:
        salt = secrets.token_hex(16)
        conn.execute(
            keys.insert().values(
                id=str(uuid.uuid4()),
                user_id=user_id,
                name="API key",
                prefix=key[: min(11, len(key) // 2)],
                salt=salt,
                key_hash=hashlib.sha256((salt + key).encode("utf-8")).hexdigest(),
                scopes=json.dumps(["full"]),
                expires_at=now + TTL_SECONDS,
                created_at=now,
            )
        )

    # Databases first made by the old peewee migrations index the column.
    for index in sa.inspect(conn).get_indexes("user"):
        if "api_key" in index["column_names"] and not index.get(
            "duplicates_constraint"
        ):
            op.drop_index(index["name"], table_name="user")
    with op.batch_alter_table("user") as batch_op:
        batch_op.drop_column("api_key")


def downgrade():
    # Hashed keys can't be turned back into keys, so every key is lost.
    with op.batch_alter_table("user") as batch_op:
        batch_op.add_column(sa.Column("api_key", sa.String(), nullable=True))
    op.drop_index("ix_api_key_prefix", table_name="api_key")
    op.drop_index("ix_api_key_user_id", table_name="api_key")
    op.drop_table("api_key")
