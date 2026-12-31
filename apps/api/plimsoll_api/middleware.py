from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from plimsoll_api.logging import request_id_var

REQUEST_ID_HEADER = "X-Request-ID"
REQUEST_ID_SCOPE_KEY = "plimsoll_request_id"
# A client may choose the ID, but it goes into every log line.
REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
MAX_BODY_BYTES = 1_048_576
DOCS_PATH = "/api/docs"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}
HSTS = "max-age=31536000; includeSubDomains"


async def request_id_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    supplied = request.headers.get(REQUEST_ID_HEADER, "")
    request_id = supplied if REQUEST_ID.match(supplied) else f"req-{uuid.uuid4().hex[:12]}"
    # Also on the scope: error handlers that run outside this middleware cannot
    # read the context variable, because it has been reset by then.
    request.scope[REQUEST_ID_SCOPE_KEY] = request_id
    token = request_id_var.set(request_id)
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers[REQUEST_ID_HEADER] = request_id
    return response


class BodyLimitMiddleware:
    """Stops reading at the limit, whatever Content-Length claimed."""

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY_BYTES) -> None:
        self._app = app
        self._limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        read = 0

        async def limited() -> Message:
            nonlocal read
            message = await receive()
            read += len(message.get("body", b""))
            if read > self._limit:
                raise HTTPException(status_code=413, detail="The request body is too large.")
            return message

        await self._app(scope, limited, send)


# Where generators come in, and the one thing that is behind it.
GENERATOR_PORT = 8001
GENERATOR_PATH = "/api/v1/agent/"


class GeneratorDoor:
    """Nothing but the generators' own channel, for what arrives at their port.

    The network opens no other port to them. Without that, a plan could try passwords as
    often as it liked: the API believes the proxy about where a request comes from, and
    cannot tell a generator that says the same.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Of the socket it arrived at, and so not something that a caller can say.
        _, port = scope.get("server") or (None, None)
        if (
            scope["type"] in ("http", "websocket")
            and port == GENERATOR_PORT
            and not scope["path"].startswith(GENERATOR_PATH)
        ):
            if scope["type"] == "websocket":
                await WebSocketClose()(scope, receive, send)
            else:
                await Response(status_code=404)(scope, receive, send)
            return
        await self._app(scope, receive, send)


def security_headers_middleware(
    *, hsts: bool
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    async def apply(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            # Swagger UI loads its own scripts; it is only served in development.
            if name == "Content-Security-Policy" and request.url.path == DOCS_PATH:
                continue
            response.headers.setdefault(name, value)
        if hsts:
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        return response

    return apply
