"""Slowing down someone guessing passwords.

Only failures are counted. Someone signing in repeatedly is using the product,
not attacking it, and throttling them would be a support ticket rather than a
control. A successful sign-in clears the count against that account, so a user
who mistypes twice and then gets it right starts clean.

Two counters, because they answer different questions:

* per account -- somebody is working through passwords for one person
* per source address -- somebody is working through accounts from one place

The per-account counter is the one that could be turned into a lock-out: a
stranger hammering a colleague's address could exhaust it. It is therefore
generous, short-lived, and cleared by any success, and the per-address counter
is the one doing the real work. Locking an account outright would hand an
attacker a denial of service wearing a security badge.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from redis.exceptions import RedisError

from plimsoll_api.config import get_settings
from plimsoll_api.errors import PlimsollError
from plimsoll_api.messaging import get_bus
from plimsoll_contracts.errors import ErrorCode

# What is tried where there is no account is counted as well, or its answer would say so.
NOBODY = "-"


def _identifier_key(identifier: str) -> str:
    # Hashed: this lands in a shared cache, and an address is personal data
    # that the throttle has no reason to store in the clear.
    digest = hashlib.sha256(identifier.strip().lower().encode()).hexdigest()[:32]
    return f"auth:fail:who:{digest}"


def _address_key(address: str) -> str:
    return f"auth:fail:ip:{address}"


def client_address(request: Request) -> str:
    """Where the request came from.

    A forwarded header is trusted only when the deployment says it sits behind
    a proxy that sets one. Trusting it by default would let anyone claim a
    fresh address per attempt and walk straight through the throttle.
    """
    if get_settings().trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            # The last entry is the one our own proxy appended. Everything
            # before it arrived from the client, who can write what they like.
            return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else "unknown"


class Throttled(PlimsollError):
    """Too many wrong passwords. Said before this one is looked at."""

    def __init__(self) -> None:
        super().__init__(
            ErrorCode.RATE_LIMITED,
            "Too many failed sign-in attempts. Try again shortly.",
            headers={"Retry-After": str(get_settings().auth_failure_window_seconds)},
        )


# An attempt that is under way has not been counted yet. Its place is given up when it ends,
# and a process that died in the middle of one holds it for no longer than this.
PLACE_SECONDS = 30
LOOK_AGAIN_SECONDS = 0.1
# At the end of the line, by Redis' clock and never level with another. By a clock of our own
# somebody could still come in before one who has been let through.
TAKE_A_PLACE = """
local now = redis.call('TIME')
now = tonumber(now[1]) + tonumber(now[2]) / 1000000
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - tonumber(ARGV[2]))
local last = redis.call('ZREVRANGE', KEYS[1], 0, 0, 'WITHSCORES')
if last[2] and tonumber(last[2]) >= now then now = tonumber(last[2]) + 0.000001 end
redis.call('ZADD', KEYS[1], string.format('%.6f', now), ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
"""


@asynccontextmanager
async def trying(
    identifier: str, address: str, *, patience: float = 10
) -> AsyncIterator[frozenset[str]]:
    """Around one look at a password. Gives the accounts with this address that may not be
    tried for now, and `NOBODY` when there was none and it was tried as often. Raises when
    nothing may be tried.

    Before the password is checked. Checking first would make the throttle a
    timing oracle: a refused request that took as long as a real check would
    tell an attacker the account exists.

    A hundred guesses at once would all find that nothing had been counted. So each takes a
    place, and waits while those before it could use up what is left. What they find out is
    counted before they give up their places, so record a failure inside of this.
    """
    settings = get_settings()
    client = get_bus().client
    who, where = _identifier_key(identifier), _address_key(address)
    places = [f"{who}:now", f"{where}:now"]
    me = uuid.uuid4().hex
    until = time.monotonic() + patience
    try:
        async with client.pipeline(transaction=True) as pipe:
            for place in places:
                pipe.eval(TAKE_A_PLACE, 1, place, me, PLACE_SECONDS)
            await pipe.execute()
        while True:
            async with client.pipeline(transaction=True) as pipe:
                pipe.get(where)
                pipe.hgetall(who)
                for place in places:
                    pipe.zrank(place, me)
                from_here, counted, before, before_here = await pipe.execute()
            if int(from_here or 0) >= settings.auth_failure_limit_per_address:
                raise Throttled
            counts = {str(account): int(count) for account, count in counted.items()}
            closed = frozenset(
                account for account, count in counts.items() if count >= settings.auth_failure_limit
            )
            most = max((n for account, n in counts.items() if account not in closed), default=0)
            if (
                most + (before or 0) < settings.auth_failure_limit
                and int(from_here or 0) + (before_here or 0)
                < settings.auth_failure_limit_per_address
            ):
                break
            if time.monotonic() >= until:
                raise Throttled
            await asyncio.sleep(LOOK_AGAIN_SECONDS)
        yield closed
    finally:
        # Also when the caller has gone: nobody else gives it back.
        await asyncio.shield(_give_up(places, me))


async def _give_up(places: Collection[str], me: str) -> None:
    async with get_bus().client.pipeline(transaction=True) as pipe:
        for place in places:
            pipe.zrem(place, me)
        await pipe.execute()


async def record_failure(identifier: str, address: str, tried: Collection[object]) -> None:
    """Against each account that the password was held against."""
    window = get_settings().auth_failure_window_seconds
    key = _identifier_key(identifier)
    async with get_bus().client.pipeline(transaction=True) as pipe:
        for account in tried or [NOBODY]:
            pipe.hincrby(key, str(account), 1)
        pipe.expire(key, window, nx=True)
        pipe.incr(_address_key(address))
        pipe.expire(_address_key(address), window, nx=True)
        await pipe.execute()


async def record_success(identifier: str, accounts: Collection[object]) -> None:
    """Clears the count of the accounts that the password opens, and of no other.

    An address may have an account in several organisations, and whoever runs one of them
    can always sign in to theirs. That says nothing about the guesses at the others. Nor
    does it about the source, which keeps its count.
    """
    await get_bus().client.hdel(_identifier_key(identifier), *map(str, accounts))


class OverRate(PlimsollError):
    def __init__(self, first: bool, *said: Any, **more: Any) -> None:
        super().__init__(*said, **more)
        # The one that went over, of all that will in this minute.
        self.first = first


async def refuse_if_over_rate(bucket: str, subject: str, limit: int) -> None:
    """At most `limit` calls a minute for one caller.

    Lets the call through when Redis is away: the API already reports itself
    not ready, and refusing everyone would turn a blip into an outage.
    """
    minute = int(time.time()) // 60
    key = f"rate:{bucket}:{subject}:{minute}"
    try:
        async with get_bus().client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, 120)
            count = int((await pipe.execute())[0])
    except (RedisError, OSError):
        return
    if count > limit:
        wait = 60 - int(time.time()) % 60
        raise OverRate(
            count == limit + 1,
            ErrorCode.RATE_LIMITED,
            f"More than {limit} requests in a minute. Try again in {wait} seconds.",
            headers={"Retry-After": str(wait)},
        )
