"""Rotating the key, as the schema's owner, over everything it encrypts."""

from __future__ import annotations

import base64
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]
SCRIPT = ROOT / "scripts/rotate-credential-key.py"
OWNER_URL = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_URL",
    "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)
# The development stack's, as compose has it.
CURRENT = "ZGV2ZWxvcG1lbnQtb25seS1rZXktMzItYnl0ZXMhISE="


def _rotate(to: str, away_from: str) -> int:
    done = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        env={
            **os.environ,
            "PLIMSOLL_ENVIRONMENT": "development",
            "PLIMSOLL_DATABASE_URL": "unused",
            "PLIMSOLL_REDIS_URL": "unused",
            "PLIMSOLL_S3_ENDPOINT": "unused",
            "PLIMSOLL_JWT_SECRET": "unused",
            "PLIMSOLL_CREDENTIAL_KEY": to,
            "PLIMSOLL_CREDENTIAL_KEYS_RETIRED": away_from,
            "PLIMSOLL_ROTATION_DATABASE_URL": OWNER_URL.replace("+psycopg", "+asyncpg"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    [found] = re.findall(r"Re-encrypted (\d+)", done.stdout)
    return int(found)


def test_every_secret_is_found_without_a_superuser() -> None:
    """The owner is bound by the policies too. A script that saw no rows would say
    there was nothing to do, and the last step would then lose them all."""
    new = base64.urlsafe_b64encode(os.urandom(32)).decode()
    moved = _rotate(new, CURRENT)
    # Back again: the stack is still running with the key it had.
    assert _rotate(CURRENT, new) == moved > 0

    with sa.create_engine(OWNER_URL).connect() as connection:
        open_tables = connection.execute(
            sa.text("SELECT relname FROM pg_class WHERE relrowsecurity AND NOT relforcerowsecurity")
        ).all()
    assert open_tables == [], "row-level security was not put back"


def test_no_secret_is_left_out_of_a_rotation() -> None:
    covered = {(table, column) for table, column, *_ in runpy.run_path(str(SCRIPT))["TABLES"]}
    with sa.create_engine(OWNER_URL).connect() as connection:
        held = {
            (row.table_name, row.column_name)
            for row in connection.execute(
                sa.text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name LIKE '%ciphertext'"
                )
            )
        }
    assert held == covered
