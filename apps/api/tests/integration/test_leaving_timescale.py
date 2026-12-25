"""A database from 0.1.x keeps its metrics when TimescaleDB goes.

Needs a server that has the extension, which the stack no longer does, so this
starts one. Without Docker, name one with PLIMSOLL_TEST_TIMESCALE_URL: a
superuser's connection, with the three roles already there.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]
IMAGE = "timescale/timescaledb:2.32.3-pg16"
PASSWORD = "plimsoll_owner_dev"


@pytest.fixture(scope="module")
def server() -> Iterator[sa.URL]:
    named = os.environ.get("PLIMSOLL_TEST_TIMESCALE_URL")
    if named:
        yield sa.make_url(named)
        return
    roles = f"{ROOT}/infrastructure/docker/postgres-init/01-roles.sql"
    container = _run(
        *("docker", "run", "-d", "--rm", "-p", "127.0.0.1::5432"),
        *("-e", "POSTGRES_PASSWORD=x", "-e", "POSTGRES_DB=plimsoll"),
        # Last, after what the image does for itself.
        *("-v", f"{roles}:/docker-entrypoint-initdb.d/zz-roles.sql:ro", IMAGE),
    )
    try:
        address = _run("docker", "port", container, "5432").split()[0]
        yield sa.make_url(f"postgresql+psycopg://postgres:x@{address}/plimsoll")
    finally:
        _run("docker", "rm", "-f", container)


def _run(*command: str, **environment: str) -> str:
    done = subprocess.run(  # noqa: S603 -- every argument is written in this file
        command,
        cwd=ROOT,
        env={**os.environ, **environment},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _alembic(url: sa.URL, revision: str) -> None:
    owner = url.set(username="plimsoll_owner", password=PASSWORD, drivername="postgresql+asyncpg")
    _run(
        *(sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", "upgrade", revision),
        PLIMSOLL_MIGRATION_DATABASE_URL=owner.render_as_string(hide_password=False),
    )


@pytest.fixture
def released(server: sa.URL) -> Iterator[sa.Engine]:
    """The schema as 0.1.2 left it, with rows of two organisations in it."""
    # Over TCP it answers only once it has finished setting itself up.
    admin = sa.create_engine(server, isolation_level="AUTOCOMMIT", poolclass=sa.NullPool)
    for attempt in range(60):
        try:
            admin.connect().close()
            break
        except sa.exc.OperationalError:
            if attempt == 59:
                raise
            time.sleep(1)

    name = f"leaving_{uuid.uuid4().hex[:8]}"
    with admin.connect() as connection:
        connection.execute(sa.text(f"CREATE DATABASE {name} OWNER plimsoll_owner"))
    url = server.set(database=name)
    engine = sa.create_engine(url, isolation_level="AUTOCOMMIT", poolclass=sa.NullPool)
    with engine.connect() as connection:
        connection.execute(sa.text("ALTER SCHEMA public OWNER TO plimsoll_owner"))
        connection.execute(sa.text("GRANT USAGE ON SCHEMA public TO plimsoll_app, plimsoll_auth"))
    _alembic(url, "0014_hardening")
    with engine.connect() as connection:
        connection.execute(sa.text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
        # As the owner, which is who made it: what the migration may do to a
        # table depends on whose it is.
        connection.execute(sa.text("SET ROLE plimsoll_owner"))
        connection.execute(sa.text("SELECT create_hypertable('performance_metrics', 'time')"))
        connection.execute(
            sa.text("SELECT add_retention_policy('performance_metrics', INTERVAL '400 days')")
        )
        connection.execute(sa.text("RESET ROLE"))
        connection.execute(
            sa.text(
                "INSERT INTO performance_metrics (time, organization_id, run_id, metric_name, "
                "metric_kind, entity_type, entity_id, value, sketch, tags) "
                "SELECT now() - i * interval '1 day', "
                "CAST(format('00000000-0000-0000-0000-00000000000%s', i % 2) AS uuid), "
                "gen_random_uuid(), 'm', 'histogram', 'transaction', 'checkout', i, "
                "decode('cafe', 'hex'), '{}' FROM generate_series(1, 300) i"
            )
        )
    try:
        yield engine
    finally:
        with admin.connect() as connection:
            connection.execute(sa.text(f"DROP DATABASE {name} WITH (FORCE)"))


def test_nothing_is_lost_and_the_extension_can_go(released: sa.Engine) -> None:
    digest = sa.text(
        "SELECT count(*), md5(string_agg(t::text, ',' ORDER BY time)) FROM performance_metrics t"
    )
    with released.connect() as connection:
        before = connection.execute(digest).one()
        assert before[0] == 300

    _alembic(released.url, "head")

    with released.connect() as connection:
        assert connection.execute(digest).one() == before
        # What was in force, and not the default.
        assert connection.execute(
            sa.text("SELECT metrics_retention() = interval '400 days'")
        ).scalar()
        # Nothing of ours is left in it. Without CASCADE, this says so.
        connection.execute(sa.text("DROP EXTENSION timescaledb"))
        assert connection.execute(digest).one() == before

        # And it is still behind the tenant boundary.
        connection.execute(sa.text("SET ROLE plimsoll_app"))
        assert connection.execute(digest).one()[0] == 0
        connection.execute(
            sa.text(
                "SELECT set_config('app.current_org_id', "
                "'00000000-0000-0000-0000-000000000001', false)"
            )
        )
        assert connection.execute(digest).one()[0] == 150
