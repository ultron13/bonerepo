"""Re-encrypt every stored credential under the current key.

A rotation is three steps, and skipping the middle one loses data:

    1. Put the new key in PLIMSOLL_CREDENTIAL_KEY and move the outgoing key
       into PLIMSOLL_CREDENTIAL_KEYS_RETIRED. Restart. Everything still opens,
       because a retired key still decrypts what it wrote.
    2. Run this. Every row is read with whichever key opens it and written back
       under the current one.
    3. Remove the retired key and restart. Nothing references it any more.

Between steps one and three the deployment holds both keys, which is the point:
a rotation that requires an outage is a rotation that does not happen.

Run with an operator connection, not the application's. Row-level security is
FORCEd on every tenant table -- it applies to the table owner too, and only a
superuser is outside it -- so a maintenance job that has to touch every
organisation's rows uses the same class of credential `pg_dump` does. That is
the security model working rather than an obstacle to it: nothing reachable
from the application can read across organisations, maintenance included.

    PLIMSOLL_ROTATION_DATABASE_URL=postgresql+asyncpg://postgres:...@host/plimsoll \\
      uv run python scripts/rotate-credential-key.py
"""

from __future__ import annotations

import asyncio
import os

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from plimsoll_api.security.secrets import credential_context, get_key_provider

# Everything the key encrypts. A table missing here is one whose secrets are
# lost at step three.
TABLES = [
    ("credentials", "ciphertext", "key_ref", True),
    ("webhook_subscriptions", "secret_ciphertext", "key_ref", False),
    ("identity_providers", "client_secret_ciphertext", "client_secret_key_ref", False),
]


async def rotate() -> int:
    dsn = os.environ.get("PLIMSOLL_ROTATION_DATABASE_URL")
    if not dsn:
        raise SystemExit(
            "Set PLIMSOLL_ROTATION_DATABASE_URL to an operator connection. "
            "Row-level security is forced on every tenant table, so the "
            "application's own role cannot see across organisations -- which is "
            "the point of it."
        )

    provider = get_key_provider()
    engine = create_async_engine(dsn)
    rotated = 0

    try:
        # One transaction for all of it: a key that cannot open some row stops
        # the rotation with nothing written, rather than half way through.
        async with engine.begin() as session:
            for table, ciphertext_column, reference_column, bound in TABLES:
                name = "name" if bound else "NULL"
                rows = (
                    await session.execute(
                        sa.text(
                            f"SELECT id, organization_id, {name} AS name, "  # noqa: S608
                            f"{ciphertext_column} AS ciphertext, {reference_column} AS key_ref "
                            f"FROM {table} FOR UPDATE"
                        )
                    )
                ).all()
                for row in rows:
                    context = credential_context(row.organization_id, row.name) if bound else b""
                    plaintext = provider.decrypt(bytes(row.ciphertext), row.key_ref, context)
                    ciphertext, key_ref = provider.encrypt(plaintext, context)
                    if key_ref == row.key_ref:
                        continue
                    await session.execute(
                        sa.text(
                            f"UPDATE {table} SET {ciphertext_column} = :ciphertext, "  # noqa: S608
                            f"{reference_column} = :key_ref WHERE id = :id"
                        ),
                        {"ciphertext": ciphertext, "key_ref": key_ref, "id": row.id},
                    )
                    rotated += 1
    finally:
        await engine.dispose()

    return rotated


if __name__ == "__main__":
    moved = asyncio.run(rotate())
    print(f"Re-encrypted {moved} secret(s) under the current key.")
