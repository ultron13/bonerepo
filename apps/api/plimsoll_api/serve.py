"""Runs the API, behind two doors.

    python -m plimsoll_api.serve

People, pipelines and the proxy come in by the first. Generators have one of their own, and
the network lets them through no other: a plan can run any code it likes in there, and it has
no business at the sign-in, nor with saying which address it comes from. What the second door
opens is in `middleware.GeneratorDoor`.
"""

from __future__ import annotations

import socket
import sys

import uvicorn

from plimsoll_api.middleware import GENERATOR_PORT

PORT = 8000
# Shutdown waits for requests, but not for ever: a socket held open by a generator would
# otherwise run into the kill that follows.
GRACEFUL_SECONDS = 20


def _listen(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("0.0.0.0", port))  # noqa: S104 - a container's, and what is published is chosen there
    listener.set_inheritable(True)
    return listener


def main() -> int:
    server = uvicorn.Server(
        uvicorn.Config(
            "plimsoll_api.main:app",
            port=PORT,
            server_header=False,
            timeout_graceful_shutdown=GRACEFUL_SECONDS,
        )
    )
    server.run(sockets=[_listen(PORT), _listen(GENERATOR_PORT)])
    return 0 if server.started else 3


if __name__ == "__main__":
    sys.exit(main())
