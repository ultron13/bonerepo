"""The agent's side of the conversation, which outlives any one connection.

The control plane restarts during a deployment, a load balancer drops an idle
socket, a network hiccups. None of that is a reason to throw away a load test,
so the link reconnects, says again where it has got to, and resends whatever
was not acknowledged.

What it does not do is carry on indefinitely by itself. A generator nobody can
reach is one nobody can stop, so after CONTROL_LOST_SECONDS without contact it
asks for its own load to end.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time
from collections import OrderedDict
from types import TracebackType
from typing import Any, Self

import websockets

from plimsoll_agent.clock import Clock
from plimsoll_contracts.agent import (
    CHECKS_PLANS,
    CONTROL_LOST_SECONDS,
    COUNTS_PARENTS,
    SENDS_ARRIVALS,
    SHARES_DATA,
    AgentState,
    Command,
    GeneratorHealth,
    Heartbeat,
    Register,
)

HEARTBEAT_SECONDS = 10
RECONNECT_CEILING_SECONDS = 10
VERSION = "0.1.6"
# Frames waiting for an acknowledgement. Bounded so that an outage cannot grow
# the agent into the memory JMeter needs. What falls off here is missing from the
# results, and the count each generator ends with is what says so.
MAX_OUTBOX = 2000
# Commands that end the load. Once one arrives, nothing un-says it.
ENDING = (Command.STOP, Command.CANCEL)

logger = logging.getLogger("plimsoll.agent")


class RegistrationRefused(Exception):
    """The control plane would not have this generator."""


class Link:
    def __init__(self, api_url: str, run_id: str, token: str, ordinal: int) -> None:
        base = api_url.replace("http://", "ws://").replace("https://", "wss://")
        self._url = f"{base}/api/v1/agent/runs/{run_id}"
        self._token = token
        self._ordinal = ordinal
        self._outbox: OrderedDict[int, dict[str, Any]] = OrderedDict()
        self._sequence = 0
        self._socket: websockets.ClientConnection | None = None
        self._registered: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        self._replies: dict[str, asyncio.Future[tuple[str, dict[str, str]]]] = {}
        self._drained = asyncio.Event()
        self._drained.set()
        self._last_contact = time.monotonic()
        self.clock = Clock()
        self._tasks: list[asyncio.Task[None]] = []
        self.command = Command.WAIT
        self.changed = asyncio.Event()
        # Set when the load must end, whoever decided it.
        self.stop = asyncio.Event()

    async def __aenter__(self) -> Self:
        self._tasks = [
            asyncio.create_task(self._keep_connected()),
            asyncio.create_task(self._heartbeat()),
        ]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def registration(self, within: float = 120) -> dict[str, Any]:
        return await asyncio.wait_for(asyncio.shield(self._registered), within)

    async def report(
        self,
        state: AgentState,
        reason: str | None = None,
        samples: int | None = None,
        health: GeneratorHealth | None = None,
    ) -> None:
        await self.send(
            {
                "type": "state",
                "state": state.value,
                "reason": reason,
                "samples": samples,
                "health": health.model_dump() if health else None,
            }
        )

    async def send(self, frame: dict[str, Any]) -> None:
        """Delivered at least once, in order, whatever happens to the socket."""
        self._sequence += 1
        frame = {**frame, "seq": self._sequence}
        self._outbox[self._sequence] = frame
        self._drained.clear()
        if len(self._outbox) > MAX_OUTBOX:
            for sequence, waiting in self._outbox.items():
                if waiting["type"] != "state":
                    del self._outbox[sequence]
                    break
        await self._transmit(frame)

    async def drain(self, within: float) -> bool:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._drained.wait(), within)
        return self._drained.is_set()

    async def artifact_url(
        self, name: str, *, attempts: int = 3
    ) -> tuple[str, dict[str, str]] | None:
        """Where to put it, and the headers to put it with."""
        for _ in range(attempts):
            reply = self._replies[name] = asyncio.get_running_loop().create_future()
            await self._transmit({"type": "artifact_url_request", "name": name})
            with contextlib.suppress(TimeoutError):
                answer: tuple[str, dict[str, str]] = await asyncio.wait_for(reply, timeout=15)
                return answer
        return None

    async def wait_for_command(self) -> Command:
        while self.command is Command.WAIT and not self.stop.is_set():
            self.changed.clear()
            await self.changed.wait()
        return Command.CANCEL if self.command is Command.WAIT else self.command

    async def _transmit(self, frame: dict[str, Any]) -> None:
        if self._socket is None:
            return
        # A send that fails is not an error here: the frame is still in the
        # outbox, and the reader is about to notice the same closed socket.
        with contextlib.suppress(websockets.WebSocketException, OSError):
            await self._socket.send(json.dumps(frame))

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            await self._transmit(Heartbeat(sent=time.monotonic()).model_dump())
            if time.monotonic() - self._last_contact > CONTROL_LOST_SECONDS:
                logger.error("no contact with the control plane; ending the load")
                self._end()

    def _end(self) -> None:
        self.stop.set()
        self.changed.set()

    async def _keep_connected(self) -> None:
        delay = 0.5
        while True:
            try:
                async with websockets.connect(
                    self._url,
                    additional_headers={"Authorization": f"Bearer {self._token}"},
                    open_timeout=15,
                    ping_interval=20,
                    max_size=8 * 1_048_576,
                ) as socket:
                    asked = time.monotonic()
                    await socket.send(
                        Register(
                            ordinal=self._ordinal,
                            version=VERSION,
                            supports=[SHARES_DATA, SENDS_ARRIVALS, CHECKS_PLANS, COUNTS_PARENTS],
                        ).model_dump_json()
                    )
                    answer = json.loads(await asyncio.wait_for(socket.recv(), 60))
                    self._handle({"sent": asked, **answer})
                    self._socket = socket
                    for frame in list(self._outbox.values()):
                        await self._transmit(frame)
                    delay = 0.5
                    async for raw in socket:
                        self._handle(json.loads(raw))
            except (websockets.WebSocketException, OSError, TimeoutError, ValueError) as exc:
                logger.warning("control channel: %s: %s", type(exc).__name__, exc)
                if _refused(exc) and not self._registered.done():
                    self._registered.set_exception(RegistrationRefused(str(exc)))
            finally:
                self._socket = None
            # Jittered: every generator of every run loses the API at once.
            await asyncio.sleep(delay * random.uniform(0.5, 1.5))  # noqa: S311
            delay = min(delay * 2, RECONNECT_CEILING_SECONDS)

    def _handle(self, message: dict[str, Any]) -> None:
        self._last_contact = time.monotonic()
        if message.get("serverTime") is not None and message.get("sent") is not None:
            self.clock.heard(
                float(message["serverTime"]), time.monotonic() - float(message["sent"])
            )
        kind = message.get("type")
        if kind == "registered" and not self._registered.done():
            self._registered.set_result(message)
        elif kind == "accepted" and message.get("seq") is not None:
            self._outbox.pop(int(message["seq"]), None)
            if not self._outbox:
                self._drained.set()
        elif kind == "artifact_url":
            reply = self._replies.pop(str(message.get("name")), None)
            if reply is not None and not reply.done():
                reply.set_result((str(message["url"]), dict(message.get("headers") or {})))
        command = message.get("command")
        if command:
            self._obey(Command(command))

    def _obey(self, command: Command) -> None:
        if self.command in ENDING or command is Command.WAIT:
            return
        self.command = command
        if command in ENDING:
            self._end()
        self.changed.set()


def _refused(exc: Exception) -> bool:
    """Told no, rather than not reached. Trying again would get the same answer."""
    if isinstance(exc, websockets.InvalidStatus):
        return exc.response.status_code in (401, 403, 404)
    if isinstance(exc, websockets.ConnectionClosed) and exc.rcvd is not None:
        return exc.rcvd.code in (4401, 4404)
    return False
