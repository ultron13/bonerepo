from __future__ import annotations

import asyncio
from typing import Protocol

from fastapi import APIRouter, FastAPI
from fastapi.responses import Response
from starlette.requests import Request
from starlette.responses import JSONResponse

from plimsoll_api.config import get_settings
from plimsoll_api.observability import render

router = APIRouter()

_CHECKS_ATTR = "plimsoll_readiness_checks"


class DependencyCheck(Protocol):
    name: str

    async def check(self) -> bool: ...


def set_readiness_checks(app: FastAPI, checks: list[DependencyCheck]) -> None:
    setattr(app.state, _CHECKS_ATTR, checks)


@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    """Liveness only. It must never touch a dependency: a failing database is a
    readiness problem, and restarting the process would not fix it."""
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False)
async def readyz(request: Request) -> JSONResponse:
    checks: list[DependencyCheck] = getattr(request.app.state, _CHECKS_ATTR, [])
    outcomes = await asyncio.gather(*(check.check() for check in checks))
    results = {check.name: ok for check, ok in zip(checks, outcomes, strict=True)}
    healthy = all(results.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ready" if healthy else "not-ready", "checks": results},
    )


@router.get("/api/v1/version")
async def version() -> dict[str, str]:
    settings = get_settings()
    return {"version": settings.version, "gitSha": settings.git_sha}


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Scraped, not browsed.

    No authentication: a scraper is not a user, and requiring a bearer token
    here means the numbers are collected by nobody. The endpoint carries no
    tenant data -- route templates, statuses, and durations -- so there is
    nothing here to protect that is not already in an access log.
    """
    body, content_type = render()
    return Response(content=body, media_type=content_type)
