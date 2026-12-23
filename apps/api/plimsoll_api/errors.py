from __future__ import annotations

import logging
import socket
from typing import Any

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from plimsoll_api.logging import request_id_var
from plimsoll_api.middleware import REQUEST_ID_HEADER, REQUEST_ID_SCOPE_KEY
from plimsoll_contracts.errors import HTTP_STATUS_FOR_CODE, ErrorCode, ErrorEnvelope

logger = logging.getLogger(__name__)

# Long enough that a retry is not part of the outage, short enough to be worth
# making. A restarting database is usually back inside this.
RETRY_AFTER_SECONDS = 5

_STATUS_TO_CODE = {
    400: ErrorCode.VALIDATION_FAILED,
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.PERMISSION_DENIED,
    404: ErrorCode.NOT_FOUND,
    # A path that exists for another method. Without this the fallback below
    # turns a 405 into a 500, which reports a client mistake as a server fault.
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    413: ErrorCode.VALIDATION_FAILED,
    422: ErrorCode.VALIDATION_FAILED,
    429: ErrorCode.RATE_LIMITED,
}


class PlimsollError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        # A refusal that carries no advice leaves a client guessing. Retry-After
        # is the one case so far, and the envelope stays the same shape.
        self.headers = headers


def _request_id(request: Request) -> str:
    """Resolve the request ID for an envelope.

    The handler for an unhandled exception runs in ServerErrorMiddleware, which
    sits *outside* the request-ID middleware and therefore after the context
    variable has been reset. The scope carries the value across that boundary.
    """
    scoped = request.scope.get(REQUEST_ID_SCOPE_KEY)
    if isinstance(scoped, str) and scoped:
        return scoped
    return request_id_var.get()


def _envelope(
    request: Request,
    code: ErrorCode,
    message: str,
    details: dict[str, Any] | None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope.of(code, message, _request_id(request), details)
    return JSONResponse(
        status_code=HTTP_STATUS_FOR_CODE[code],
        content=envelope.model_dump(mode="json", exclude_none=True),
        headers={REQUEST_ID_HEADER: _request_id(request), **(headers or {})},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(PlimsollError)
    async def _plimsoll(request: Request, exc: PlimsollError) -> JSONResponse:
        return _envelope(request, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException) -> JSONResponse:
        code = _STATUS_TO_CODE.get(exc.status_code, ErrorCode.INTERNAL)
        return _envelope(request, code, str(exc.detail), None, dict(exc.headers or {}))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"field": ".".join(str(p) for p in error["loc"][1:]), "problem": error["msg"]}
            for error in exc.errors()
        ]
        return _envelope(
            request,
            ErrorCode.VALIDATION_FAILED,
            "The request could not be accepted. See details for every problem found.",
            {"fields": fields},
        )

    def _unavailable(what: str) -> Any:
        async def handler(request: Request, exc: Exception) -> JSONResponse:
            logger.warning("%s is unreachable: %s: %s", what, type(exc).__name__, exc)
            return _envelope(
                request,
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                f"The {what} is temporarily unreachable. The request was not applied.",
                None,
                {"Retry-After": str(RETRY_AFTER_SECONDS)},
            )

        return handler

    # A dependency being away is not a fault in the request, and the shape of
    # "away" is not one exception.
    #
    # OperationalError is SQLAlchemy's wrapper for the connection itself --
    # refused, dropped, timed out -- as opposed to DataError or IntegrityError,
    # which are things a statement did and are genuinely the caller's problem.
    #
    # socket.gaierror and the builtin ConnectionError arrive unwrapped, because
    # a host that no longer resolves fails before any driver is involved. That
    # is the ordinary shape of an outage in a container network or behind a
    # Kubernetes Service with no endpoints, and it was what this system
    # actually raised when its database was stopped -- the first version of
    # this handler caught OperationalError alone and never fired.
    for failure in (OperationalError, socket.gaierror, ConnectionError):
        app.add_exception_handler(failure, _unavailable("database"))
    app.add_exception_handler(RedisConnectionError, _unavailable("message broker"))

    @app.exception_handler(IntegrityError)
    async def _integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        """Two callers reached for the same name, or for something being deleted.
        The services report the cases they expect; this is the race between
        their check and the write, and it is still not a server fault."""
        logger.info("A constraint refused a write: %s", type(exc.orig).__name__)
        return _envelope(
            request,
            ErrorCode.CONFLICT,
            "This conflicts with something that already exists or was just changed. "
            "Reload and try again.",
            None,
        )

    @app.exception_handler(DBAPIError)
    async def _database(request: Request, exc: DBAPIError) -> JSONResponse:
        # Class 22 is "data exception": a number too large for its column, a
        # NUL in a string. The statement is ours; the value was the caller's.
        if str(getattr(exc.orig, "sqlstate", "") or "").startswith("22"):
            return _envelope(request, ErrorCode.VALIDATION_FAILED, "A value is out of range.", None)
        return await _unhandled(request, exc)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # This runs outside the request-ID middleware, whose context variable is
        # already reset. Without setting it again the log line for the failure
        # is the one line that cannot be found by the ID the caller was told.
        token = request_id_var.set(_request_id(request))
        try:
            logger.error("Unhandled exception", exc_info=exc)
        finally:
            request_id_var.reset(token)
        return _envelope(
            request,
            ErrorCode.INTERNAL,
            "An unexpected error occurred. Quote the request ID when reporting it.",
            None,
        )
