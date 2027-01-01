"""Durable queueing and live announcements, both on Redis.

ADR-0005 chose Redis Streams for v0.1 and put a seam in front of it so RabbitMQ
or Kafka is a configuration change rather than a refactor. Everything the
platform enqueues goes through `MessageBus`; nothing calls redis directly.

Delivery is at-least-once. That is not a caveat to work around -- it is the
contract consumers are written against.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol, cast

import redis.asyncio as redis
from redis.exceptions import ResponseError

from plimsoll_api.config import get_settings

RUNS_EXECUTION = "runs.execution"
# Diagnostics, asked of the worker because it is the only process holding a
# container runtime. Kept off the execution stream so a probe can never sit
# behind a run, nor a run behind a probe.
POOL_PROBES = "pools.probe"
# Sketches on their way from generators to the merge. Kept off the execution
# stream: metrics are high volume and a slow merge must never delay a run.
METRICS_INGESTION = "metrics.ingestion"
# Grouped failures. Same loop as the metrics, distinguished by `kind`: one
# consumer group is simpler than two for data that arrives together.
ERRORS_KIND = "error"
WORKER_GROUP = "orchestrators"
METRICS_GROUP = "metrics"

# How many entries a stream keeps. Sized by how fast each fills rather than by
# how important it is: metrics arrive from every generator every few seconds,
# and the rest arrive when somebody does something.
DEFAULT_STREAM_CAP = 10_000
STREAM_CAPS = {METRICS_INGESTION: 200_000}


def run_channel(run_id: Any) -> str:
    """Commands for one run's agents. Namespaced so a listener cannot subscribe
    to another run by guessing a shorter key."""
    return f"runs:{run_id}:commands"


def live_channel(run_id: Any) -> str:
    """Where one run's live events are published, and nowhere else.

    Namespaced like the command channel so a subscriber cannot reach another
    run's stream by guessing a shorter key.
    """
    return f"runs:{run_id}:live"


def probe_channel(probe_id: Any) -> str:
    """Where the answer to one probe is published, and nowhere else."""
    return f"pools:probe:{probe_id}"


# What is kept only to save work.
KEPT_SECONDS = 3600


@dataclass(frozen=True)
class Delivery:
    id: str
    stream: str
    payload: dict[str, str]


class MessageBus(Protocol):
    async def publish(self, stream: str, payload: dict[str, str]) -> str: ...

    async def ensure_group(self, stream: str, group: str) -> None: ...

    async def read(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]: ...

    async def acknowledge(self, stream: str, group: str, delivery: Delivery) -> None: ...

    async def reclaim_stale(
        self, stream: str, group: str, consumer: str, *, idle: timedelta, count: int = 100
    ) -> list[Delivery]: ...

    async def announce(self, channel: str, payload: dict[str, str]) -> None: ...


# Half of what Redis accepts by default, for one process.
MAX_CONNECTIONS = 5_000


class RedisStreamBus:
    def __init__(self, url: str | None = None) -> None:
        self._client = redis.from_url(
            url or get_settings().redis_url,
            decode_responses=True,
            # No read timeout: a blocking read and a quiet subscription are both
            # meant to wait. A connection that has died is found by the check.
            socket_connect_timeout=5,
            # Every generator and everybody watching a run holds one of these open.
            # The library stops at a hundred, and the hundred-and-first generator
            # would lose its control plane and end its own load.
            max_connections=MAX_CONNECTIONS,
            health_check_interval=30,
        )

    @property
    def client(self) -> redis.Redis:
        """For the few things that need Redis as a store rather than a bus --
        counters with a lifetime, not messages. They share the connection pool
        rather than opening a second one."""
        return self._client

    async def publish(self, stream: str, payload: dict[str, str]) -> str:
        # redis-py's stub is invariant in the field/value dict and, with
        # decode_responses=True, still types the id as `bytes | str`; both are
        # library-typing gaps, not ambiguity about what xadd actually returns.
        message_id = await self._client.xadd(
            stream,
            cast(dict[Any, Any], payload),
            # A stream nothing trims grows for ever. Every consumer here
            # acknowledges, but acknowledgement does not remove an entry --
            # Redis keeps it until something says otherwise, so the memory
            # only goes one way and the end of that is an eviction or an OOM
            # that takes the control plane with it.
            #
            # Approximate, because exact trimming walks the stream on every
            # add and this is the hot path for metrics. The cap is a backstop
            # for a consumer that has stalled, not the normal path: entries
            # are read within seconds. A consumer far enough behind to be
            # trimmed has lost data, and losing a window of metrics is
            # degraded reporting rather than a failed run -- which is what the
            # ingestion path already says about a batch it cannot write.
            maxlen=STREAM_CAPS.get(stream, DEFAULT_STREAM_CAP),
            approximate=True,
        )
        return cast(str, message_id)

    async def ensure_group(self, stream: str, group: str) -> None:
        try:
            # mkstream so a consumer may start before the first producer.
            await self._client.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def read(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        response = await self._client.xreadgroup(
            group, consumer, {stream: ">"}, count=count, block=block_ms
        )
        # XREADGROUP's real shape with decode_responses=True: a list of
        # (stream name, [(message id, field dict), ...]) pairs. The stub types
        # this as a loose Any-laden union, so narrow it to what redis sends.
        entries = cast(list[tuple[str, list[tuple[str, dict[str, str]]]]], response or [])
        return [
            Delivery(id=message_id, stream=stream_name, payload=payload)
            for stream_name, messages in entries
            for message_id, payload in messages
        ]

    async def acknowledge(self, stream: str, group: str, delivery: Delivery) -> None:
        await self._client.xack(stream, group, delivery.id)

    async def reclaim_stale(
        self, stream: str, group: str, consumer: str, *, idle: timedelta, count: int = 100
    ) -> list[Delivery]:
        """Take over messages a dead consumer is still holding, `count` of them or a few more.

        Redis looks at so many at a time and says where it got to. Those that somebody is at
        work on are passed over, and it can come back with none and have more to look at.
        """
        taken: list[Delivery] = []
        cursor = "0-0"
        while len(taken) < count:
            cursor, messages, _ = await self._client.xautoclaim(
                stream,
                group,
                consumer,
                int(idle.total_seconds() * 1000),
                start_id=cursor,
                count=count,
            )
            taken += [
                Delivery(id=message_id, stream=stream, payload=payload)
                for message_id, payload in messages
            ]
            if cursor == "0-0":
                break
        return taken

    async def backlog(self, stream: str, group: str) -> tuple[float, int]:
        """How many seconds behind the group is, and how much it has read and not
        finished. Entries are named for the millisecond they arrived in."""
        try:
            info = await self._client.xinfo_stream(stream)
            groups = await self._client.xinfo_groups(stream)
        except ResponseError:
            # No stream yet, so nothing on it.
            return 0.0, 0
        mine = next((item for item in groups if item["name"] == group), None)
        if mine is None:
            return 0.0, 0
        newest, read = (
            int(str(name).partition("-")[0])
            for name in (info["last-generated-id"], mine["last-delivered-id"])
        )
        return max(newest - read, 0) / 1000, int(mine["pending"])

    async def settle(self, stream: str, group: str, *, within: float) -> bool:
        """Wait until the group has read and finished everything on the stream."""
        deadline = asyncio.get_running_loop().time() + within
        while True:
            groups = await self._client.xinfo_groups(stream)
            mine = next((item for item in groups if item["name"] == group), None)
            if mine is None:
                return True
            # `lag` is None when the server cannot tell, after a trim for
            # instance, and unknown is not the same as nothing.
            if mine["pending"] == 0 and mine.get("lag") == 0:
                return True
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(0.25)

    async def lease(self, key: str, holder: str, seconds: int) -> bool:
        """Take or renew. False when somebody else holds it."""
        taken = await self._client.eval(
            "local held = redis.call('GET', KEYS[1]) "
            "if held and held ~= ARGV[1] then return 0 end "
            "redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2]) return 1",
            1,
            key,
            holder,
            str(seconds),
        )
        return bool(taken)

    async def release(self, key: str, holder: str) -> None:
        await self._client.eval(
            "if redis.call('GET', KEYS[1]) == ARGV[1] then redis.call('DEL', KEYS[1]) end return 1",
            1,
            key,
            holder,
        )

    async def keep(self, key: str, value: str) -> None:
        """For what can be worked out again. Lost with the broker, or in an hour."""
        await self._client.set(key, value, ex=KEPT_SECONDS)

    async def kept(self, key: str) -> str | None:
        found = await self._client.get(key)
        return None if found is None else str(found)

    async def count(self, key: str) -> int:
        """How often this was called for the key, by whichever worker, this one included."""
        async with self._client.pipeline(transaction=True) as both:
            both.incr(key)
            both.expire(key, KEPT_SECONDS)
            times, _ = await both.execute()
        return int(times)

    async def announce(self, channel: str, payload: dict[str, str]) -> None:
        await self._client.publish(channel, json.dumps(payload))

    @asynccontextmanager
    async def listen(self, channel: str) -> AsyncIterator[AsyncIterator[dict[str, str]]]:
        pubsub = self._client.pubsub()
        await pubsub.subscribe(channel)

        async def messages() -> AsyncIterator[dict[str, str]]:
            async for raw in pubsub.listen():
                if raw["type"] == "message":
                    decoded: dict[str, str] = json.loads(raw["data"])
                    yield decoded

        try:
            yield messages()
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()


_bus: RedisStreamBus | None = None


def get_bus() -> RedisStreamBus:
    """One client per process; redis-py pools its connections internally."""
    global _bus
    if _bus is None:
        _bus = RedisStreamBus()
    return _bus
