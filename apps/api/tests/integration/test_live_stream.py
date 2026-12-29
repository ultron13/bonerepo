"""The dashboard's socket: events while the run is still running."""

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
import redis.asyncio as redis
import websockets

from plimsoll_api.messaging import live_channel
from plimsoll_api.seed import DEMO_TEST_ID
from tests.integration.conftest import ADMIN, API_URL, VIEWER
from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

pytestmark = pytest.mark.integration

REDIS_URL = os.environ.get("PLIMSOLL_REDIS_URL", "redis://localhost:6379/0")
WS_URL = API_URL.replace("http://", "ws://")


def _stop_and_settle(token: str, run_id: str) -> None:
    """Synchronous on purpose: the client is blocking, so it runs in a thread
    rather than on the loop the socket is using."""
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        client.headers["Authorization"] = f"Bearer {token}"
        client.post(f"/api/v1/runs/{run_id}/stop")
        _await_status(client, run_id, TERMINAL, timeout=300)


def _token(account: dict[str, str]) -> str:
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        return str(client.post("/api/v1/auth/login", json=account).json()["accessToken"])


@asynccontextmanager
async def _watch(run_id: object, token: str) -> AsyncIterator[websockets.ClientConnection]:
    """The way a browser does it: it cannot set a header, and a token in the
    URL would be written into every access log on the way."""
    async with websockets.connect(f"{WS_URL}/ws/runs/{run_id}") as socket:
        await socket.send(json.dumps({"type": "auth", "token": token}))
        yield socket


async def _refusal(run_id: object, token: str) -> int | None:
    async with _watch(run_id, token) as socket:
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await asyncio.wait_for(socket.recv(), timeout=15)
    return closed.value.rcvd.code if closed.value.rcvd else None


async def test_a_bad_token_is_refused_however_it_arrives() -> None:
    assert await _refusal(uuid.uuid4(), "not-a-token") == 4401
    with pytest.raises(websockets.InvalidStatus):
        async with websockets.connect(
            f"{WS_URL}/ws/runs/{uuid.uuid4()}",
            additional_headers={"Authorization": "Bearer not-a-token"},
        ):
            pass


async def test_a_token_in_the_address_is_not_looked_at() -> None:
    token = await asyncio.to_thread(_token, ADMIN)
    async with websockets.connect(f"{WS_URL}/ws/runs/{uuid.uuid4()}?token={token}") as socket:
        await socket.send(json.dumps({"type": "auth", "token": ""}))
        with pytest.raises(websockets.ConnectionClosed):
            await asyncio.wait_for(socket.recv(), timeout=15)


async def test_another_site_cannot_open_the_socket() -> None:
    """CORS does not cover WebSockets, so the server has to."""
    with pytest.raises(websockets.InvalidStatus):
        async with websockets.connect(
            f"{WS_URL}/ws/runs/{uuid.uuid4()}", origin=websockets.Origin("https://evil.example")
        ):
            pass


async def test_a_socket_for_an_unknown_run_is_refused() -> None:
    """The run row is the authorisation boundary, and row-level security means
    another organisation's run reads as absent rather than denied -- so the
    refusal tells an outsider nothing about whether the run exists."""
    token = await asyncio.to_thread(_token, ADMIN)
    assert await _refusal(uuid.uuid4(), token) == 4404


async def test_watchers_who_leave_are_let_go(admin_client: httpx.Client) -> None:
    """Each viewer holds a subscription. A closed tab used to keep its one for
    as long as the API lived."""
    token = await asyncio.to_thread(_token, ADMIN)
    started = await asyncio.to_thread(admin_client.post, f"/api/v1/tests/{DEMO_TEST_ID}/runs")
    run_id = started.json()["id"]
    channel = live_channel(run_id)
    client = redis.from_url(REDIS_URL, decode_responses=True)

    async def subscribers() -> int:
        return int(dict(await client.pubsub_numsub(channel)).get(channel, 0))

    try:
        async with _watch(run_id, token) as socket:
            await asyncio.wait_for(socket.recv(), timeout=15)
            async with asyncio.timeout(10):
                while await subscribers() != 1:  # noqa: ASYNC110
                    await asyncio.sleep(0.05)
        async with asyncio.timeout(10):
            while await subscribers() != 0:  # noqa: ASYNC110
                await asyncio.sleep(0.05)
    finally:
        await client.aclose()
        await asyncio.to_thread(admin_client.post, f"/api/v1/runs/{run_id}/cancel")


async def test_a_viewer_may_watch_a_run() -> None:
    """Watching results is a read."""
    token = await asyncio.to_thread(_token, VIEWER)
    admin = await asyncio.to_thread(_token, ADMIN)

    def start() -> str:
        with httpx.Client(base_url=API_URL, timeout=30) as client:
            client.headers["Authorization"] = f"Bearer {admin}"
            test_id = _short_test(client, seconds=20, users=2)
            return str(client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])

    run_id = await asyncio.to_thread(start)
    async with _watch(run_id, token) as socket:
        first = json.loads(await asyncio.wait_for(socket.recv(), timeout=15))
        assert first["type"] == "run.status"

    def finish() -> None:
        with httpx.Client(base_url=API_URL, timeout=30) as client:
            client.headers["Authorization"] = f"Bearer {admin}"
            _await_status(client, run_id, TERMINAL, timeout=300)

    await asyncio.to_thread(finish)


async def test_windows_arrive_while_the_run_is_still_running() -> None:
    """The point of streaming, asserted where it cannot pass after the fact.

    A metric event must land before the run reaches a terminal state; a socket
    that only delivered after completion would be a slower way to read the
    results endpoint.
    """
    token = await asyncio.to_thread(_token, ADMIN)

    def start() -> str:
        with httpx.Client(base_url=API_URL, timeout=30) as client:
            client.headers["Authorization"] = f"Bearer {token}"
            test_id = _short_test(client, seconds=45, users=4)
            return str(client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])

    def status(run_id: str) -> str:
        with httpx.Client(base_url=API_URL, timeout=30) as client:
            client.headers["Authorization"] = f"Bearer {token}"
            return str(client.get(f"/api/v1/runs/{run_id}/status").json()["status"])

    run_id = await asyncio.to_thread(start)
    metric = None
    try:
        async with _watch(run_id, token) as socket:
            deadline = asyncio.get_running_loop().time() + 200
            while asyncio.get_running_loop().time() < deadline:
                try:
                    event = json.loads(await asyncio.wait_for(socket.recv(), timeout=20))
                except TimeoutError:
                    continue
                if event["type"] == "metric":
                    metric = event
                    break
                if event.get("status") in TERMINAL:
                    break
    finally:
        await asyncio.to_thread(_stop_and_settle, token, run_id)

    assert metric is not None, "no metric event arrived over the socket"
    assert metric["transaction"]
    assert int(metric["count"]) > 0
    # Derived at push time from that window's merged sketch, not carried.
    assert int(metric["p95"]) >= int(metric["p50"])
    assert status(run_id) in TERMINAL


async def test_the_stream_and_the_results_endpoint_agree() -> None:
    """A window can be announced more than once.

    Samples belonging to it may be read after it was drained, so the worker
    merges and re-announces. Each announcement therefore carries the running
    total for that window, not the increment -- a subscriber keyed on
    (transaction, window) and taking the latest must end up with the number the
    results endpoint reports, or the dashboard and the report disagree.
    """
    token = await asyncio.to_thread(_token, ADMIN)

    def start() -> str:
        with httpx.Client(base_url=API_URL, timeout=30) as client:
            client.headers["Authorization"] = f"Bearer {token}"
            test_id = _short_test(client, seconds=30, users=4)
            return str(client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])

    def summary(run_id: str) -> dict[str, int]:
        with httpx.Client(base_url=API_URL, timeout=30) as client:
            client.headers["Authorization"] = f"Bearer {token}"
            _await_status(client, run_id, TERMINAL, timeout=300)
            body = client.get(f"/api/v1/runs/{run_id}/metrics").json()
            return {item["transaction"]: item["count"] for item in body["transactions"]}

    run_id = await asyncio.to_thread(start)
    latest: dict[tuple[str, str], int] = {}
    async with _watch(run_id, token) as socket:
        deadline = asyncio.get_running_loop().time() + 200
        while asyncio.get_running_loop().time() < deadline:
            try:
                event = json.loads(await asyncio.wait_for(socket.recv(), timeout=25))
            except TimeoutError:
                break
            if event["type"] == "metric":
                key = (event["transaction"], event["windowStart"])
                count = int(event["count"])
                # A window never goes backwards: it is a total, not a delta.
                assert count >= latest.get(key, 0), (key, latest.get(key), count)
                latest[key] = count
            if event.get("status") in TERMINAL:
                break

    counts = await asyncio.to_thread(summary, run_id)
    streamed: dict[str, int] = {}
    for (transaction, _), count in latest.items():
        streamed[transaction] = streamed.get(transaction, 0) + count

    assert streamed, "nothing was streamed"
    for transaction, total in streamed.items():
        assert counts.get(transaction) == total, (transaction, counts.get(transaction), total)


@pytest.mark.parametrize(
    ("change", "code"),
    [("deactivate", 4404), ("demote", 4401)],
)
async def test_the_live_view_ends_when_somebody_s_right_to_it_does(
    admin_client: httpx.Client, change: str, code: int
) -> None:
    """A token says who somebody was when it was made, and a run can last for hours."""
    ask = asyncio.to_thread
    email = f"watcher-{uuid.uuid4().hex[:8]}@example.com"
    body = {"email": email, "name": "Watcher", "orgRole": "ORG_ADMIN"}
    person = (await ask(admin_client.post, "/api/v1/users", json=body)).json()
    token = await ask(_token, {"email": email, "password": person["temporaryPassword"]})
    run_id = (await ask(admin_client.post, f"/api/v1/tests/{DEMO_TEST_ID}/runs")).json()["id"]
    address = f"/api/v1/users/{person['id']}"
    try:
        async with _watch(run_id, token) as socket:
            await asyncio.wait_for(socket.recv(), timeout=15)
            if change == "deactivate":
                changed = await ask(admin_client.post, f"{address}/deactivate")
            else:
                changed = await ask(admin_client.patch, address, json={"orgRole": "VIEWER"})
            assert changed.status_code == 200, changed.text
            with pytest.raises(websockets.ConnectionClosed) as closed:
                async with asyncio.timeout(15):
                    while True:
                        await socket.recv()
        assert closed.value.rcvd is not None
        assert closed.value.rcvd.code == code
        # And the same token opens no other.
        assert await _refusal(run_id, token) == code
    finally:
        await ask(admin_client.post, f"/api/v1/runs/{run_id}/cancel")
        await ask(admin_client.post, f"{address}/deactivate")
