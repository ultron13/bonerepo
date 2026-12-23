from __future__ import annotations

import asyncio

import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from plimsoll_api import storage

# A probe that hangs tells the orchestrator nothing.
CHECK_SECONDS = 3


class PostgresCheck:
    name = "postgres"

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def check(self) -> bool:
        try:
            async with asyncio.timeout(CHECK_SECONDS), self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            return True
        except Exception:
            return False


class RedisCheck:
    name = "redis"

    def __init__(self, url: str) -> None:
        self._url = url

    async def check(self) -> bool:
        try:
            async with aioredis.from_url(
                self._url, socket_timeout=CHECK_SECONDS, socket_connect_timeout=CHECK_SECONDS
            ) as client:
                await client.ping()
            return True
        except Exception:
            return False


class ObjectStoreCheck:
    """Asks for the bucket, which every S3-compatible store answers -- unlike a
    vendor's own health path, which only that vendor serves."""

    name = "objectstore"

    async def check(self) -> bool:
        try:
            await asyncio.to_thread(storage.check_bucket)
            return True
        except Exception:
            return False
