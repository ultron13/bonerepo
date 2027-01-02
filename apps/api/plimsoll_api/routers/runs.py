from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Collection
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse, RedirectResponse, Response

from plimsoll_api import storage
from plimsoll_api.config import get_settings
from plimsoll_api.dependencies import CurrentPrincipal, TenantSession, within_rate
from plimsoll_api.errors import PlimsollError
from plimsoll_api.messaging import get_bus, run_channel
from plimsoll_api.pagination import page_of, position_from
from plimsoll_api.reporting import report as reporting
from plimsoll_api.repositories import run_errors as errors_repo
from plimsoll_api.repositories import runs as repo
from plimsoll_api.security.permissions import ANY_PROJECT, WHAT_THEY_SEE, Permission, requires
from plimsoll_api.security.reach import session_for
from plimsoll_api.services import (
    baselines,
    idempotency,
    performance_tests,
    projects,
    results,
    starting,
    timeline,
)
from plimsoll_api.services import runs as service
from plimsoll_contracts.agent import Command, GeneratorHealth
from plimsoll_contracts.check import MOST_BYTES, REPORT_NAME, CheckReport
from plimsoll_contracts.comparison import RunComparison
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.metrics import LONGEST_LABEL
from plimsoll_contracts.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, Page
from plimsoll_contracts.results import (
    ErrorGroup,
    RunErrorsResponse,
    RunMetricsResponse,
    RunTimeline,
)
from plimsoll_contracts.runs import (
    GeneratorView,
    RunResponse,
    RunsCancelled,
    RunStart,
    RunStatusResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["runs"])

REPORTS_PER_MINUTE = 30
PDFS_AT_ONCE = asyncio.Semaphore(2)


def _listed(row: Any) -> RunResponse:
    """Without the per-transaction results, which belong to one run's page and
    would make a page of two hundred runs enormous."""
    response = _response(row)
    response.test_name, response.project_name = row.test_name, row.project_name
    if response.summary:
        response.summary = {
            key: value for key, value in response.summary.items() if key not in results.KEPT
        }
    return response


def _response(row: Any) -> RunResponse:
    return RunResponse(
        id=row.id,
        project_id=row.project_id,
        performance_test_id=row.performance_test_id,
        run_number=row.run_number,
        status=row.status,
        trigger_source=row.trigger_source,
        degraded=row.degraded,
        check=bool(row.configuration_snapshot.get("check")),
        started_at=row.started_at,
        ended_at=row.ended_at,
        created_at=row.created_at,
        configuration_snapshot=row.configuration_snapshot,
        summary=row.summary,
        sla_result=row.sla_result,
    )


@router.post(
    "/api/v1/tests/{test_id}/runs",
    response_model=RunResponse,
    status_code=201,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE, of="test_id"))],
)
async def start_run(
    test_id: uuid.UUID,
    principal: CurrentPrincipal,
    body: RunStart | None = None,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=255)] = None,
) -> RunResponse:
    """Preflight runs first and refuses the whole run, listing every failure.

    No session is held while it talks to Git, so this endpoint opens three short
    transactions rather than one long one.
    """
    ref, check = (body.ref, body.check) if body else (None, False)
    await within_rate(
        principal, "runs", str(principal.organization_id), get_settings().runs_per_minute
    )

    if idempotency_key is not None:
        # The answer may be one that was kept for somebody else.
        async with session_for(principal) as session:
            await performance_tests.require(session, test_id)

    async def start() -> RunResponse:
        return _response(await starting.start(test_id, principal, ref, check=check))

    return await idempotency.once(
        principal.organization_id,
        idempotency_key,
        "POST /tests/{id}/runs",
        # Without a ref, as it always was: a key may be older than this server.
        f"{test_id}@{ref}" * bool(ref) + str(test_id) * (not ref) + ":check" * check,
        RunResponse,
        start,
    )


@router.get(
    "/api/v1/runs",
    response_model=Page[RunResponse],
    dependencies=[Depends(requires(Permission.TEST_READ, of=WHAT_THEY_SEE))],
)
async def list_recent_runs(
    session: TenantSession,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: str | None = None,
) -> Page[RunResponse]:
    """What a person wants on landing: the newest runs, wherever they came from."""
    rows = await repo.list_page_for_org(session, limit=limit + 1, after=position_from(cursor))
    return page_of(rows, limit, _listed)


@router.get(
    "/api/v1/projects/{project_id}/runs",
    response_model=Page[RunResponse],
    dependencies=[Depends(requires(Permission.TEST_READ, of="project_id"))],
)
async def list_runs(
    project_id: uuid.UUID,
    session: TenantSession,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: str | None = None,
) -> Page[RunResponse]:
    await projects.require(session, project_id)
    rows = await repo.list_page_for_project(
        session, project_id, limit=limit + 1, after=position_from(cursor)
    )
    return page_of(rows, limit, _listed)


@router.get(
    "/api/v1/runs/{run_id}",
    response_model=RunResponse,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run(run_id: uuid.UUID, session: TenantSession) -> RunResponse:
    response = _response(await service.require(session, run_id))
    if response.summary:
        # Numbers for the next comparison and not for a person.
        response.summary.pop(results.KEPT_STRETCHES, None)
        response.summary.pop(results.KEPT_STEADY_STRETCHES, None)
    return response


def _health(said: dict[str, Any] | None) -> dict[str, float]:
    if said is None:
        return {}
    health = GeneratorHealth.model_validate(said)
    return {
        "watched_seconds": round(health.watched_seconds, 1),
        "starved_seconds": round(health.starved_seconds, 1),
        "clock_correction_seconds": round(health.clock_correction, 3),
    }


@router.get(
    "/api/v1/runs/{run_id}/status",
    response_model=RunStatusResponse,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run_status(run_id: uuid.UUID, session: TenantSession) -> RunStatusResponse:
    row = await service.require(session, run_id)
    generators = await repo.generators_for(session, run_id)
    return RunStatusResponse(
        id=row.id,
        status=row.status,
        degraded=row.degraded,
        started_at=row.started_at,
        ended_at=row.ended_at,
        generators=[
            GeneratorView(
                ordinal=generator.ordinal,
                status=generator.status,
                assigned_users=generator.assigned_users,
                last_heartbeat=generator.last_heartbeat,
                detail=generator.detail,
                **_health(generator.health),
            )
            for generator in generators
        ],
    )


async def _tell(run_ids: Collection[uuid.UUID], command: Command) -> None:
    """It is decided by now, and this only makes it quicker. A generator that hears nothing is
    told with its next heartbeat, or removed by the worker, which reads the status. So a
    failure is not the caller's: they would be told that nothing was stopped.

    Each on its own: one that cannot be told must not keep the rest from being.
    """
    told = await asyncio.gather(
        *(
            get_bus().announce(run_channel(run_id), {"command": command.value})
            for run_id in run_ids
        ),
        return_exceptions=True,
    )
    if failures := sum(isinstance(result, BaseException) for result in told):
        logger.warning("could not tell %d run(s) at once to %s", failures, command.value)


@router.post(
    "/api/v1/runs/{run_id}/stop",
    response_model=RunResponse,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE, of="run_id"))],
)
async def stop_run(run_id: uuid.UUID, principal: CurrentPrincipal) -> RunResponse:
    """Wind the run down: the load stops, and what ran still counts."""
    async with session_for(principal) as session:
        row = await service.request_stop(session, principal, run_id, cancel=False)
    await _tell([run_id], Command.STOP)
    return _response(row)


@router.post(
    "/api/v1/runs/{run_id}/cancel",
    response_model=RunResponse,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE, of="run_id"))],
)
async def cancel_run(run_id: uuid.UUID, principal: CurrentPrincipal) -> RunResponse:
    """Abandon the run: it ends now, and its result is not a result."""
    async with session_for(principal) as session:
        row = await service.request_stop(session, principal, run_id, cancel=True)
    await _tell([run_id], Command.CANCEL)
    return _response(row)


@router.post(
    "/api/v1/runs/cancel-all",
    response_model=RunsCancelled,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE, of=ANY_PROJECT))],
)
async def cancel_every_run(principal: CurrentPrincipal) -> RunsCancelled:
    """For the moment when something is hit that should not be: every run that the caller
    may stop ends now. Whoever may cancel one may cancel them all. It says how many
    go on, so that nobody thinks that everything stopped."""
    async with session_for(principal) as session:
        cancelled, left = await service.cancel_all(session, principal)
    await _tell(cancelled, Command.CANCEL)
    return RunsCancelled(cancelled=cancelled, left=left)


@router.get(
    "/api/v1/runs/{run_id}/artifacts",
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def list_artifacts(run_id: uuid.UUID, session: TenantSession) -> dict[str, Any]:
    """Reading results is a read: TEST_READ is enough."""
    # require() first: the object store knows nothing about tenancy, so the
    # authorisation has to happen against the run row.
    await service.require(session, run_id)
    return {
        "items": [
            {**item, "generator": int(item["key"].split("/")[-2])}
            for item in await asyncio.to_thread(storage.list_prefix, f"runs/{run_id}/generators/")
        ]
    }


@router.get(
    "/api/v1/runs/{run_id}/artifacts/{name}",
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def download_artifact(
    run_id: uuid.UUID,
    name: str,
    session: TenantSession,
    generator: Annotated[int, Query(ge=0)] = 0,
    accept: Annotated[str, Header()] = "",
) -> Response:
    """Every generator uploads files of the same names, so `generator` says
    whose. The first one's is the default.

    A client that follows links gets a redirect. One that asks for JSON gets the
    address: a browser holding a bearer token cannot follow a redirect with it,
    and must not put it in a link.
    """
    await service.require(session, run_id)
    # Listing rather than constructing the key is deliberate: the response can
    # only ever name an object that already exists under this run's prefix.
    matches = [
        item
        for item in await asyncio.to_thread(
            storage.list_prefix, f"runs/{run_id}/generators/{generator}/"
        )
        if item["name"] == name
    ]
    if not matches:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such artifact.")
    # Signed for the public endpoint: this link is followed by a browser or a
    # CLI outside the cluster, not by an agent inside it.
    url = await asyncio.to_thread(storage.presign_get_public, matches[0]["key"], filename=name)
    if "application/json" in accept:
        return JSONResponse({"url": url})
    return RedirectResponse(url, status_code=302)


@router.get(
    "/api/v1/runs/{run_id}/check",
    response_model=CheckReport,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def check_report(run_id: uuid.UUID, session: TenantSession) -> CheckReport:
    """What one user met on the way through the plan. Written by the generator, so it is
    read as anything from outside is: no more than its size, and only what fits."""
    run = await service.require(session, run_id)
    if not run.configuration_snapshot.get("check"):
        raise PlimsollError(ErrorCode.NOT_FOUND, "That run was not a check.")
    prefix = f"runs/{run_id}/generators/0/"
    found = [
        item
        for item in await asyncio.to_thread(storage.list_prefix, prefix)
        if item["name"] == REPORT_NAME
    ]
    if not found:
        raise PlimsollError(ErrorCode.NOT_FOUND, "This check has left no report.")
    try:
        if found[0]["size"] > MOST_BYTES:
            raise ValueError("too large")
        return CheckReport.model_validate_json(
            await asyncio.to_thread(storage.get_bytes, found[0]["key"])
        )
    except ValueError as exc:
        raise PlimsollError(ErrorCode.NOT_FOUND, "This check's report cannot be read.") from exc


@router.get(
    "/api/v1/runs/{run_id}/metrics",
    response_model=RunMetricsResponse,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run_metrics(run_id: uuid.UUID, session: TenantSession) -> RunMetricsResponse:
    """Per-transaction percentiles, derived once from merged sketches.

    Reading results is a read, so TEST_READ is enough.
    """
    return await results.for_run(session, run_id)


@router.get(
    "/api/v1/runs/{run_id}/timeline",
    response_model=RunTimeline,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run_timeline(
    run_id: uuid.UUID,
    session: TenantSession,
    transaction: Annotated[str | None, Query(max_length=LONGEST_LABEL)] = None,
) -> RunTimeline:
    """What its charts are drawn from, while it runs and afterwards: of all requests, or
    of one transaction."""
    return await timeline.for_run(session, run_id, transaction)


@router.get(
    "/api/v1/runs/{run_id}/comparison",
    response_model=RunComparison | None,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run_comparison(
    run_id: uuid.UUID,
    session: TenantSession,
    against: Annotated[uuid.UUID | None, Query(alias="with")] = None,
) -> RunComparison | None:
    """With the run it names, or else as it was compared when it ended: null when
    the test had no baseline then."""
    if against is not None:
        return await baselines.with_run(session, run_id, against)
    kept = ((await service.require(session, run_id)).summary or {}).get(results.KEPT_COMPARISON)
    return RunComparison.model_validate(kept) if kept else None


@router.get(
    "/api/v1/runs/{run_id}/report",
    response_class=Response,
    responses={200: {"content": {"text/html": {}, "application/pdf": {}, "text/csv": {}}}},
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run_report(
    run_id: uuid.UUID,
    principal: CurrentPrincipal,
    kind: Annotated[Literal["html", "pdf", "csv"], Query(alias="format")] = "html",
) -> Response:
    """One file about a finished run, for people who cannot sign in, or for a spreadsheet."""
    # Setting a page is seconds of work, and nobody needs many.
    await within_rate(principal, "reports", str(principal.organization_id), REPORTS_PER_MINUTE)
    async with session_for(principal) as session:
        facts = await reporting.gather(session, run_id)
    if kind == "csv":
        body, media = reporting.as_csv(facts).encode(), "text/csv; charset=utf-8"
    elif kind == "html":
        html = await asyncio.to_thread(reporting.as_html, facts)
        body, media = html.encode(), "text/html; charset=utf-8"
    else:
        html = await asyncio.to_thread(reporting.as_html, facts)
        async with PDFS_AT_ONCE:
            body, media = await asyncio.to_thread(reporting.as_pdf, html), "application/pdf"
    return Response(
        body,
        media_type=media,
        # Kept and passed on, never opened as a page of this site.
        headers={"Content-Disposition": f'attachment; filename="{facts.filename}.{kind}"'},
    )


@router.get(
    "/api/v1/runs/{run_id}/errors",
    response_model=RunErrorsResponse,
    dependencies=[Depends(requires(Permission.TEST_READ, of="run_id"))],
)
async def get_run_errors(run_id: uuid.UUID, session: TenantSession) -> RunErrorsResponse:
    """Failures grouped by what they are, most frequent first."""
    await service.require(session, run_id)
    rows = await errors_repo.for_run(session, run_id)
    items = [
        ErrorGroup(
            fingerprint=row.fingerprint,
            error_code=row.error_code,
            message=row.message,
            transaction=row.transaction,
            count=row.count,
            first_seen=row.first_seen,
            last_seen=row.last_seen,
            sample=(row.sample_detail or {}).get("detail"),
        )
        for row in rows
    ]
    return RunErrorsResponse(run_id=run_id, total=sum(item.count for item in items), items=items)
