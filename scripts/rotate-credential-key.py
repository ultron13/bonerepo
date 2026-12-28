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

Run as the schema's owner, not as the application. Row-level security is FORCEd
on every tenant table, and applies to its owner too, so this lifts that from each
table for as long as its one transaction lasts -- which only the owner may do.
Nothing reachable from the application can read across organisations,
maintenance included.

    PLIMSOLL_ROTATION_DATABASE_URL=postgresql+asyncpg://plimsoll_owner:...@host/plimsoll \\
      uv run python scripts/rotate-credential-key.py
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from plimsoll_api.routers.destinations import token_context
from plimsoll_api.routers.notifications import target_context
from plimsoll_api.security.secrets import credential_context, get_key_provider

# Everything the key encrypts. A table missing here is one whose secrets are
# lost at step three.
TABLES = [
    ("credentials", "ciphertext", "key_ref", True),
    ("webhook_subscriptions", "secret_ciphertext", "key_ref", False),
    ("identity_providers", "client_secret_ciphertext", "client_secret_key_ref", False),
    ("result_destinations", "token_ciphertext", "token_key_ref", False),
    ("notification_channels", "target_ciphertext", "target_key_ref", False),
]


def _context(table: str, row: Any, bound: bool) -> bytes:
    if table == "result_destinations":
        return token_context(row.organization_id, row.id)
    if table == "notification_channels":
        return target_context(row.organization_id, row.id)
    return credential_context(row.organization_id, row.name, row.project_id) if bound else b""


async def rotate() -> int:
    dsn = os.environ.get("PLIMSOLL_ROTATION_DATABASE_URL")
    if not dsn:
        raise SystemExit(
            "Set PLIMSOLL_ROTATION_DATABASE_URL to the schema owner's connection. "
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
                # Refused to anybody but the owner, which matters more than it looks:
                # a role that sees no rows would report that there was nothing to
                # do, and step three would then lose every secret there is.
                await session.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
                bound_to = "name, project_id" if bound else "NULL AS name, NULL AS project_id"
                rows = (
                    await session.execute(
                        sa.text(
                            f"SELECT id, organization_id, {bound_to}, "  # noqa: S608
                            f"{ciphertext_column} AS ciphertext, {reference_column} AS key_ref "
                            f"FROM {table} WHERE {ciphertext_column} IS NOT NULL FOR UPDATE"
                        )
                    )
                ).all()
                for row in rows:
                    context = _context(table, row, bound)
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
                await session.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    finally:
        await engine.dispose()

    return rotated


if __name__ == "__main__":
    moved = asyncio.run(rotate())
    print(f"Re-encrypted {moved} secret(s) under the current key.")
