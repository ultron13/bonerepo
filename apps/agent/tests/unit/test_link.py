"""The connection breaks. The run does not."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
import websockets

from plimsoll_agent import channel
from plimsoll_agent.channel import Link, RegistrationRefused
from plimsoll_contracts.agent import AgentState, Command

REGISTERED = {"type": "registered", "command": "WAIT", "desiredState": "STARTING"}


class ControlPlane:
    """Enough of one to be connected to, lost, and connected to again."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self.connections = 0
        self.acknowledge = True
        self.command = "WAIT"
        self.ahead = 3600.0
        self.refuse: int | None = None
        self.sockets: list[websockets.ServerConnection] = []

    async def __call__(self, socket: websockets.ServerConnection) -> None:
        if self.refuse is not None:
            await socket.close(code=self.refuse)
            return
        self.connections += 1
        self.sockets.append(socket)
        async for raw in socket:
            frame = json.loads(raw)
            self.frames.append(frame)
            if frame["type"] == "register":
                await socket.send(
                    json.dumps(
                        {**REGISTERED, "command": self.command, "serverTime": time.time() + 3600}
                    )
                )
            elif frame["type"] == "heartbeat":
                await socket.send(
                    json.dumps(
                        {
                            "type": "heartbeat_ack",
                            "command": self.command,
                            "sent": frame["sent"],
                            "serverTime": time.time() + self.ahead,
                        }
                    )
                )
            elif frame.get("seq") and self.acknowledge:
                await socket.send(json.dumps({"type": "accepted", "seq": frame["seq"]}))

    def states(self) -> list[str]:
        return [frame["state"] for frame in self.frames if frame["type"] == "state"]


@asynccontextmanager
async def _linked(plane: ControlPlane) -> AsyncIterator[Link]:
    async with websockets.serve(plane, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        async with Link(f"http://127.0.0.1:{port}", "run", "token", 0) as link:
            yield link


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():  # noqa: ASYNC110 - there is no event to wait on
            await asyncio.sleep(0.01)


async def test_what_was_not_acknowledged_is_sent_again() -> None:
    plane = ControlPlane()
    plane.acknowledge = False
    async with _linked(plane) as link:
        await link.registration()
        await link.report(AgentState.READY)
        await _until(lambda: plane.states() == ["READY"])

        plane.acknowledge = True
        await plane.sockets[0].close()
        await _until(lambda: plane.connections == 2 and len(plane.states()) == 2)

        # The same frame, and recognisably so: the number is what lets the
        # other end merge a metrics window once however often it arrives.
        first, second = (frame for frame in plane.frames if frame["type"] == "state")
        assert first == second
        assert await link.drain(within=5)


async def test_frames_sent_while_disconnected_arrive_in_order() -> None:
    plane = ControlPlane()
    async with _linked(plane) as link:
        await link.registration()
        await plane.sockets[0].close()
        await _until(lambda: link._socket is None)
        await link.report(AgentState.READY)
        await link.report(AgentState.RUNNING)
        assert await link.drain(within=10)
    assert plane.states() == ["READY", "RUNNING"]


async def test_a_stop_ends_the_load_and_cannot_be_unsaid() -> None:
    plane = ControlPlane()
    async with _linked(plane) as link:
        await link.registration()
        await plane.sockets[0].send(json.dumps({"type": "command", "command": "START"}))
        assert await asyncio.wait_for(link.wait_for_command(), 5) is Command.START
        assert not link.stop.is_set()

        await plane.sockets[0].send(json.dumps({"type": "command", "command": "STOP"}))
        await asyncio.wait_for(link.stop.wait(), 5)
        await plane.sockets[0].send(json.dumps({"type": "command", "command": "START"}))
        await asyncio.sleep(0.05)
        assert link.command is Command.STOP


async def test_a_command_missed_while_away_is_learned_on_return() -> None:
    plane = ControlPlane()
    async with _linked(plane) as link:
        await link.registration()
        plane.command = "CANCEL"
        await plane.sockets[0].close()
        await asyncio.wait_for(link.stop.wait(), 10)
        assert link.command is Command.CANCEL


async def test_a_generator_nobody_can_reach_stops_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody could tell it to stop, so it must not need telling."""
    monkeypatch.setattr(channel, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(channel, "CONTROL_LOST_SECONDS", 0.3)
    plane = ControlPlane()
    async with websockets.serve(plane, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        async with Link(f"http://127.0.0.1:{port}", "run", "token", 0) as link:
            await link.registration()
            await asyncio.sleep(0.5)
            assert not link.stop.is_set(), "heartbeats are contact"
            server.close()
            await server.wait_closed()
            await asyncio.wait_for(link.stop.wait(), 5)


async def test_a_refusal_is_not_retried_for_ever() -> None:
    plane = ControlPlane()
    plane.refuse = 4401
    async with _linked(plane) as link:
        with pytest.raises(RegistrationRefused):
            await link.registration(within=5)


async def test_an_outage_cannot_fill_the_generators_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "MAX_OUTBOX", 10)
    link = Link("http://127.0.0.1:1", "run", "token", 0)
    await link.report(AgentState.RUNNING)
    for _ in range(50):
        await link.send({"type": "metrics", "windows": []})
    assert len(link._outbox) == 10
    # Live detail goes; where the generator has got to does not.
    assert next(frame["type"] for frame in link._outbox.values()) == "state"


async def test_it_learns_what_time_the_control_plane_has(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "HEARTBEAT_SECONDS", 0.05)
    plane = ControlPlane()
    async with _linked(plane) as link:
        await link.registration()
        link.clock.settle()
        assert link.clock.correction == pytest.approx(3600, abs=1)
        await asyncio.sleep(0.2)
        assert link.clock.report()["clock_moved"] < 1
        plane.ahead = 3700
        await _until(lambda: link.clock.report()["clock_moved"] > 90)
        assert link.clock.correction == pytest.approx(3600, abs=1)
