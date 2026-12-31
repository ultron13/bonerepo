"""What a generator reaches at its own port: its channel, and nothing else.

The code in one is somebody's plan, and may try whatever it can reach."""

from typing import Any

import pytest

from plimsoll_api.main import create_app
from plimsoll_api.middleware import GENERATOR_PATH, GENERATOR_PORT, GeneratorDoor


async def _ask(kind: str, path: str, port: int | None) -> list[dict[str, Any]]:
    """What comes back, and "through" when it reached what is behind the door."""
    said: list[dict[str, Any]] = []

    async def behind(scope: Any, receive: Any, send: Any) -> None:
        said.append({"type": "through"})

    async def receive() -> dict[str, Any]:
        return {"type": f"{kind}.connect"}

    async def send(message: Any) -> None:
        said.append(dict(message))

    scope: dict[str, Any] = {"type": kind, "path": path, "method": "POST", "headers": []}
    if port is not None:
        scope["server"] = ("10.0.0.2", port)
    await GeneratorDoor(behind)(scope, receive, send)
    return said


THROUGH = [{"type": "through"}]


async def test_the_channel_is_open_at_both() -> None:
    """Generators of a version before, and of who has not changed their settings, come in by
    the first."""
    for port in (GENERATOR_PORT, 8000):
        assert await _ask("websocket", f"{GENERATOR_PATH}runs/1", port) == THROUGH


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/auth/login",
        "/api/v1/agent",
        "/api/v1/agentless/",
        "//api/v1/agent/runs/1",
        "/metrics",
        "/",
    ],
)
async def test_nothing_else_is(path: str) -> None:
    assert (await _ask("http", path, GENERATOR_PORT))[0]["status"] == 404
    assert (await _ask("websocket", path, GENERATOR_PORT))[0]["type"] == "websocket.close"
    for port in (8000, None):
        assert await _ask("http", path, port) == THROUGH


async def test_it_does_not_stand_in_the_way_of_starting() -> None:
    assert await _ask("lifespan", "", GENERATOR_PORT) == THROUGH


def test_the_api_stands_behind_it() -> None:
    """Outermost, so that nothing answers before it."""
    outermost: Any = create_app().user_middleware[0].cls
    assert outermost is GeneratorDoor
