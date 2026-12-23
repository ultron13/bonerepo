from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, text

from plimsoll_api.config import get_settings
from plimsoll_api.db.base import Base

# Imported for the side effect of registering every table on Base.metadata.
import plimsoll_api.db.models  # noqa: F401  isort: skip

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _sync_url() -> str:
    # Alembic runs synchronously; swap the async driver for psycopg.
    url = get_settings().migration_database_url
    if not url:
        raise SystemExit("Set PLIMSOLL_MIGRATION_DATABASE_URL to the schema owner's connection.")
    return url.replace("+asyncpg", "+psycopg")


def run_migrations_offline() -> None:
    context.configure(url=_sync_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_sync_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            # Two deployments at once take turns. And a migration that cannot
            # get its table lock gives up rather than queueing in front of every
            # request that wants the same table.
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('plimsoll-migrations'))")
            )
            connection.execute(text("SET LOCAL lock_timeout = '15s'"))
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
