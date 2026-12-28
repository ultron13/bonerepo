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

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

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


class Account(BaseModel):
    username: str
    password: str


class Order(BaseModel):
    product: int


# A small shop for the plans in examples/plans. Nothing in it fails on purpose: somebody
# learning from an error has to be able to believe it.


@app.get("/products")
async def products() -> dict[str, list[dict[str, object]]]:
    await asyncio.sleep(random.uniform(20, 80) / 1000)  # noqa: S311
    return {"products": [{"id": 1, "name": "Compass"}, {"id": 2, "name": "Lantern"}]}


@app.post("/sessions", status_code=201)
async def sessions(account: Account) -> dict[str, str]:
    await asyncio.sleep(random.uniform(50, 150) / 1000)  # noqa: S311
    if not account.username or not account.password:
        raise HTTPException(status_code=401, detail="Unknown account.")
    return {"token": f"session-of-{account.username}"}


@app.post("/orders", status_code=201)
async def orders(order: Order, authorization: str = Header(default="")) -> dict[str, object]:
    await asyncio.sleep(random.uniform(80, 250) / 1000)  # noqa: S311
    if not authorization.startswith("Bearer session-of-"):
        raise HTTPException(status_code=401, detail="Sign in first.")
    return {"product": order.product, "status": "confirmed"}


@app.get("/stalls")
async def stalls() -> dict[str, str]:
    """What a long pause of a collector or a lock does to everyone at once."""
    into = time.time() % STALLS_EVERY
    await asyncio.sleep(max(STALLS_FOR - into, 0))
    return {"transaction": "stalls", "status": "ok"}


@app.get("/never")
async def never() -> None:
    """A target that takes a request and says nothing more."""
    await asyncio.Event().wait()


@app.get("/moved")
async def moved() -> RedirectResponse:
    return RedirectResponse("/browse")


@app.get("/page")
async def page() -> HTMLResponse:
    """With two pictures in it, one of which is not there."""
    return HTMLResponse(
        '<html><body data-is="transaction"><img src="/healthz"><img src="/gone"></body></html>'
    )
