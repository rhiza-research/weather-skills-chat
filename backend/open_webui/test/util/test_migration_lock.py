"""Servers starting together run the alembic migrations one at a time."""

import os
import threading

import pytest
from sqlalchemy import create_engine, text

DATABASE_URL = os.environ.get("DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL.startswith("postgresql"), reason="advisory locks need Postgres"
)


def test_migration_waits_for_the_lock():
    from open_webui.config import run_migrations
    from open_webui.internal.db import MIGRATION_LOCK_KEY

    engine = create_engine(DATABASE_URL)
    key = {"key": MIGRATION_LOCK_KEY}
    with engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(:key)"), key)
        holder.commit()
        migration = threading.Thread(target=run_migrations, daemon=True)
        migration.start()
        migration.join(2)
        assert migration.is_alive(), "migrated without waiting for the lock"

        holder.execute(text("SELECT pg_advisory_unlock(:key)"), key)
        holder.commit()
        migration.join(30)
        assert not migration.is_alive()

        # The migration's connection closed, so the lock is free again.
        assert holder.execute(text("SELECT pg_try_advisory_lock(:key)"), key).scalar()
    engine.dispose()
