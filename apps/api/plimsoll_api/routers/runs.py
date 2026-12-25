from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse, RedirectResponse, Response

from plimsoll_api import storage
from plimsoll_api.config import get_settings
from plimsoll_api.db.session import session_for_org
from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.errors import PlimsollError
from plimsoll_api.messaging import RUNS_EXECUTION, get_bus, run_channel
from plimsoll_api.pagination import page_of, position_from
from plimsoll_api.reporting import report as reporting
from plimsoll_api.repositories import run_errors as errors_repo
from plimsoll_api.repositories import runs as repo
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.security.throttle import refuse_if_over_rate
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import (
    baselines,
    idempotency,
    limits,
    performance_tests,
    pools,
    preflight,
    results,
    target_policy,
)
from plimsoll_api.services import runs as service
from plimsoll_contracts.agent import Command
from plimsoll_contracts.comparison import RunComparison
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, Page
from plimsoll_contracts.performance_tests import WorkloadSpec
from plimsoll_contracts.results import ErrorGroup, RunErrorsResponse, RunMetricsResponse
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
    dependencies=[Depends(requires(Permission.TEST_EXECUTE))],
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
    ref = body.ref if body else None
    await refuse_if_over_rate(
        "runs", str(principal.organization_id), get_settings().runs_per_minute
    )
    return await idempotency.once(
        principal.organization_id,
        idempotency_key,
        "POST /tests/{id}/runs",
        # Without a ref, as it always was: a key may be older than this server.
        f"{test_id}@{ref}" if ref else str(test_id),
        RunResponse,
        lambda: _start(test_id, principal, ref),
    )


async def _start(test_id: uuid.UUID, principal: AccessClaims, ref: str | None) -> RunResponse:
    async with session_for_org(principal.organization_id) as session:
        inputs = await preflight.gather(session, test_id, ref)
        document = await performance_tests.require(session, test_id)
        workload = WorkloadSpec.model_validate(document.row.configuration)
        pool = await pools.require(session, workload.generator_pool_id)
        policy = await target_policy.current_policy(session)
        sla_rules = [rule.model_dump(mode="json") for rule in document.sla_rules]
        baseline = await baselines.current(session, test_id)

    assessment = await preflight.assess(inputs)
    if not assessment.report.ok:
        raise PlimsollError(
            ErrorCode.TEST_NOT_RUNNABLE,
            "This test cannot run yet.",
            {"checks": [check.model_dump(mode="json") for check in assessment.report.checks]},
        )

    async with session_for_org(principal.organization_id) as session:
        # Asked again, alone: another run may have started while Git was read.
        await limits.claim(
            session,
            principal.organization_id,
            document.row.project_id,
            users=workload.virtual_users,
            seconds=workload.duration_seconds,
        )
        allocation = await pools.claim(session, workload.generator_pool_id, workload.virtual_users)
        snapshot = service.build_snapshot(
            inputs,
            assessment,
            workload=workload,
            allocation=allocation,
            target_policy_version=policy.version if policy is not None else 0,
            sla_rules=sla_rules,
            pool=pool,
            baseline=baseline.model_dump(mode="json") if baseline else None,
        )
        row = await service.create(session, principal, test_id, snapshot)

    # After the commit: a transaction is never held open across a network call.
    try:
        await get_bus().publish(
            RUNS_EXECUTION,
            {"runId": str(row.id), "organizationId": str(principal.organization_id)},
        )
    # Any broker failure is the same failure: the run is not going to be picked up.
    except Exception as exc:
        async with session_for_org(principal.organization_id) as session:
            await repo.transition(session, row.id, expected=["QUEUED"], to="FAILED", ended=True)
            await repo.set_summary(session, row.id, {"error": "The run could not be queued."})
        raise PlimsollError(
            ErrorCode.INTERNAL, "The run could not be queued; nothing was started."
        ) from exc

    return _response(row)


@router.get(
    "/api/v1/runs",
    response_model=Page[RunResponse],
    dependencies=[Depends(requires(Permission.TEST_READ))],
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
    dependencies=[Depends(requires(Permission.TEST_READ))],
)
async def list_runs(
    project_id: uuid.UUID,
    session: TenantSession,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: str | None = None,
) -> Page[RunResponse]:
    rows = await repo.list_page_for_project(
        session, project_id, limit=limit + 1, after=position_from(cursor)
    )
    return page_of(rows, limit, _listed)


@router.get(
    "/api/v1/runs/{run_id}",
    response_model=RunResponse,
    dependencies=[Depends(requires(Permission.TEST_READ))],
)
async def get_run(run_id: uuid.UUID, session: TenantSession) -> RunResponse:
    response = _response(await service.require(session, run_id))
    if response.summary:
        # Numbers for the next comparison and not for a person.
        response.summary.pop(results.KEPT_STRETCHES, None)
    return response


@router.get(
    "/api/v1/runs/{run_id}/status",
    response_model=RunStatusResponse,
    dependencies=[Depends(requires(Permission.TEST_READ))],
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
            )
            for generator in generators
        ],
    )


@router.post(
    "/api/v1/runs/{run_id}/stop",
    response_model=RunResponse,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE))],
)
async def stop_run(run_id: uuid.UUID, principal: CurrentPrincipal) -> RunResponse:
    """Wind the run down: the load stops, and what ran still counts."""
    async with session_for_org(principal.organization_id) as session:
        row = await service.request_stop(session, principal, run_id, cancel=False)
    await get_bus().announce(run_channel(run_id), {"command": Command.STOP.value})
    return _response(row)


@router.post(
    "/api/v1/runs/{run_id}/cancel",
    response_model=RunResponse,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE))],
)
async def cancel_run(run_id: uuid.UUID, principal: CurrentPrincipal) -> RunResponse:
    """Abandon the run: it ends now, and its result is not a result."""
    async with session_for_org(principal.organization_id) as session:
        row = await service.request_stop(session, principal, run_id, cancel=True)
    await get_bus().announce(run_channel(run_id), {"command": Command.CANCEL.value})
    return _response(row)


@router.post(
    "/api/v1/runs/cancel-all",
    response_model=RunsCancelled,
    dependencies=[Depends(requires(Permission.TEST_EXECUTE))],
)
async def cancel_every_run(principal: CurrentPrincipal) -> RunsCancelled:
    """For the moment when something is hit that should not be: every run of the
    organisation ends now. Whoever may cancel one may cancel them all."""
    async with session_for_org(principal.organization_id) as session:
        cancelled = await service.cancel_all(session, principal)
    # Each on its own: one that cannot be told must not keep the rest from being.
    # A generator that hears nothing is removed by the worker, which reads the status.
    told = await asyncio.gather(
        *(
            get_bus().announce(run_channel(run_id), {"command": Command.CANCEL.value})
            for run_id in cancelled
        ),
        return_exceptions=True,
    )
    if failures := sum(isinstance(result, BaseException) for result in told):
        logger.warning("could not tell %d cancelled runs at once", failures)
    return RunsCancelled(cancelled=cancelled)


@router.get(
    "/api/v1/runs/{run_id}/artifacts",
    dependencies=[Depends(requires(Permission.TEST_READ))],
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
    dependencies=[Depends(requires(Permission.TEST_READ))],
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
    "/api/v1/runs/{run_id}/metrics",
    response_model=RunMetricsResponse,
    dependencies=[Depends(requires(Permission.TEST_READ))],
)
async def get_run_metrics(run_id: uuid.UUID, session: TenantSession) -> RunMetricsResponse:
    """Per-transaction percentiles, derived once from merged sketches.

    Reading results is a read, so TEST_READ is enough.
    """
    return await results.for_run(session, run_id)


@router.get(
    "/api/v1/runs/{run_id}/comparison",
    response_model=RunComparison | None,
    dependencies=[Depends(requires(Permission.TEST_READ))],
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
    responses={200: {"content": {"text/html": {}, "application/pdf": {}}}},
    dependencies=[Depends(requires(Permission.TEST_READ))],
)
async def get_run_report(
    run_id: uuid.UUID,
    principal: CurrentPrincipal,
    kind: Annotated[Literal["html", "pdf"], Query(alias="format")] = "html",
) -> Response:
    """One file about a finished run, for people who cannot sign in."""
    # Setting a page is seconds of work, and nobody needs many.
    await refuse_if_over_rate("reports", str(principal.organization_id), REPORTS_PER_MINUTE)
    async with session_for_org(principal.organization_id) as session:
        facts = await reporting.gather(session, run_id)
    html = await asyncio.to_thread(reporting.as_html, facts)
    if kind == "html":
        body, media = html.encode(), "text/html; charset=utf-8"
    else:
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
    dependencies=[Depends(requires(Permission.TEST_READ))],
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
