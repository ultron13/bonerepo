"""A deliberately latency-shaped system under test.

A static response would produce a degenerate distribution and make the merged
percentile demonstration in slice 4 meaningless, so each endpoint has its own
latency band and a small error rate. The latency is random and the errors are not:
a short run that happened to have none looked like Plimsoll losing them.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import Counter

from fastapi import FastAPI, HTTPException

LATENCY_PROFILE_MS: dict[str, tuple[int, int]] = {
    "login": (40, 180),
    "browse": (25, 120),
    "cart": (60, 260),
    "checkout": (120, 900),
}

# One request in this many fails, counted for each endpoint.
FAIL_EVERY = 100

# Of every so many seconds it answers nobody for so many, and then all who waited.
STALLS_EVERY = 30
STALLS_FOR = 10

_served: Counter[str] = Counter()

app = FastAPI(title="Plimsoll demo target")


async def _serve(name: str) -> dict[str, str]:
    low, high = LATENCY_PROFILE_MS[name]
    await asyncio.sleep(random.uniform(low, high) / 1000)  # noqa: S311
    _served[name] += 1
    if _served[name] % FAIL_EVERY == 0:
        raise HTTPException(status_code=500, detail="Simulated downstream failure.")
    return {"transaction": name, "status": "ok"}


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/login")
async def login() -> dict[str, str]:
    return await _serve("login")


@app.get("/browse")
async def browse() -> dict[str, str]:
    return await _serve("browse")


@app.get("/cart")
async def cart() -> dict[str, str]:
    return await _serve("cart")


@app.get("/checkout")
async def checkout() -> dict[str, str]:
    return await _serve("checkout")


@app.get("/stalls")
async def stalls() -> dict[str, str]:
    """What a long pause of a collector or a lock does to everyone at once."""
    into = time.time() % STALLS_EVERY
    await asyncio.sleep(max(STALLS_FOR - into, 0))
    return {"transaction": "stalls", "status": "ok"}
