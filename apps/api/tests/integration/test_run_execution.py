"""The whole path, over HTTP: a run starts, containers appear, it completes."""

import asyncio
import time
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.session import session_for_org
from plimsoll_api.repositories import metrics as metrics_repo
from plimsoll_api.repositories import runs as runs_repo

pytestmark = pytest.mark.integration

TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}


def _short_test(
    client: httpx.Client,
    seconds: int = 10,
    users: int = 2,
    pool_id: str | None = None,
    rules: list[dict[str, Any]] | None = None,
    ramp: int = 1,
) -> str:
    project_id = str(
        client.post(
            "/api/v1/projects",
            json={"name": "Execution", "projectKey": f"X{uuid.uuid4().hex[:8].upper()}"},
        ).json()["id"]
    )
    repo_id = str(
        client.post(
            f"/api/v1/projects/{project_id}/script-repos",
            json={
                "name": f"repo-{uuid.uuid4().hex[:6]}",
                "repoUrl": "http://script-fixture/public/plans.git",
                "planPath": "perf/checkout.jmx",
                "defaultRef": "main",
            },
        ).json()["id"]
    )
    pool_id = pool_id or next(
        str(item["id"])
        for item in client.get("/api/v1/generator-pools?limit=200").json()["items"]
        if item["name"] == "local-docker"
    )
    return str(
        client.post(
            f"/api/v1/projects/{project_id}/tests",
            json={
                "name": "Short run",
                "configuration": {
                    "virtualUsers": users,
                    "durationSeconds": seconds,
                    "rampUpSeconds": ramp,
                    "generatorPoolId": pool_id,
                },
                "plans": [{"scriptRepoId": repo_id, "virtualUsers": users, "executionOrder": 1}],
                "slaRules": rules or [],
            },
        ).json()["id"]
    )


def _await_status(
    client: httpx.Client, run_id: str, wanted: set[str], timeout: int = 120
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = client.get(f"/api/v1/runs/{run_id}/status").json()
        if last["status"] in wanted:
            return dict(last)
        time.sleep(2)
    raise AssertionError(f"run stayed at {last.get('status')}: {last}")


def test_a_run_reaches_running_and_then_completes(admin_client: httpx.Client) -> None:
    test_id = _short_test(admin_client, seconds=10)
    run_id = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]

    running = _await_status(admin_client, run_id, {"RUNNING"})
    assert all(g["status"] in {"RUNNING", "READY"} for g in running["generators"])

    completed = _await_status(admin_client, run_id, TERMINAL)
    assert completed["status"] == "COMPLETED", completed
    assert completed["endedAt"] is not None

    # The bundle digest is part of what the run is pinned to, beside the commit
    # SHAs: a run that cannot say which bytes it executed is not reproducible.
    snapshot = admin_client.get(f"/api/v1/runs/{run_id}").json()["configurationSnapshot"]
    assert len(snapshot["bundleSha256"]) == 64, snapshot.get("bundleSha256")


def test_every_generator_registers_and_heartbeats(admin_client: httpx.Client) -> None:
    test_id = _short_test(admin_client, seconds=10, users=2)
    run_id = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
    running = _await_status(admin_client, run_id, {"RUNNING"})
    assert len(running["generators"]) >= 1
    assert all(g["lastHeartbeat"] is not None for g in running["generators"])
    _await_status(admin_client, run_id, TERMINAL)


async def _measured_and_stored(org_id: uuid.UUID, run_id: str) -> tuple[int, int]:
    async with session_for_org(org_id) as session:
        generators = await runs_repo.generators_for(session, uuid.UUID(run_id))
        stored = await metrics_repo.samples_stored(session, uuid.UUID(run_id))
    assert all(row.samples_measured is not None for row in generators), generators
    return sum(row.samples_measured for row in generators), stored


async def test_a_run_is_only_as_good_as_the_measurements_that_arrived(
    admin_client: httpx.Client, admin_org: uuid.UUID
) -> None:
    """The generators say how many they took, and what is stored is held against it."""

    def run() -> str:
        test_id = _short_test(admin_client, seconds=10)
        started = str(admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])
        ended = _await_status(admin_client, started, TERMINAL)
        assert ended["status"] == "COMPLETED"
        assert not ended["degraded"]
        return started

    run_id = await asyncio.to_thread(run)
    measured, stored = await _measured_and_stored(admin_org, run_id)
    assert measured == stored > 0

    # One generator took seven more than anybody has. Judged again, as it would
    # have been the first time.
    async with session_for_org(admin_org) as session:
        await session.execute(
            sa.text(
                "UPDATE run_generators SET samples_measured = samples_measured + 7 "
                "WHERE run_id = :run AND ordinal = 0"
            ),
            {"run": run_id},
        )
        await session.execute(
            sa.text("UPDATE test_runs SET status = 'RUNNING', ended_at = NULL WHERE id = :run"),
            {"run": run_id},
        )
    ended = await asyncio.to_thread(_await_status, admin_client, run_id, TERMINAL, 180)
    assert ended["status"] == "COMPLETED"
    assert ended["degraded"]
    judged = (await asyncio.to_thread(admin_client.get, f"/api/v1/runs/{run_id}")).json()
    assert judged["summary"]["missingSamples"] == 7
    assert "never arrived" in judged["summary"]["sla"]["detail"]


@pytest.mark.parametrize(("cpus", "starved"), [(0.2, True), (2, False)])
def test_a_generator_that_was_the_limit_is_not_blamed_on_the_target(
    admin_client: httpx.Client, cpus: float, starved: bool
) -> None:
    """The same load, the same target and the real engine. Only the generator differs.

    The limit cannot be kept by anybody, so the healthy one breaks it and is believed."""
    pool_id = admin_client.post(
        "/api/v1/generator-pools",
        json={
            "name": f"cpu-{cpus}-{uuid.uuid4().hex[:8]}",
            "runtime": "docker",
            "config": {"image": "ghcr.io/ultron13/generator:dev", "cpuLimit": cpus},
            "maxGenerators": 1,
            "maxVusPerGenerator": 50,
        },
    ).json()["id"]
    impossible = {
        "name": "Instant",
        "metric": "p95",
        "operator": "lt",
        "threshold": 1,
        "unit": "ms",
        "severity": "ERROR",
    }
    test_id = _short_test(admin_client, seconds=40, users=20, pool_id=pool_id, rules=[impossible])
    run_id = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
    ended = _await_status(admin_client, run_id, TERMINAL, timeout=400)
    assert ended["status"] == "COMPLETED", ended

    run = admin_client.get(f"/api/v1/runs/{run_id}").json()
    [generator] = ended["generators"]
    said = (generator, run["summary"]["sla"])
    assert generator["watchedSeconds"] > 0, said
    # Every container here has the clock of its host.
    assert generator["clockCorrectionSeconds"] == 0, said
    assert run["slaResult"] == ("INCONCLUSIVE" if starved else "FAIL"), said
    assert run["degraded"] is starved, said
    if starved:
        assert generator["starvedSeconds"] >= 10, said
        assert "Too little processor: generator 0 for" in run["summary"]["sla"]["detail"]
        assert " UTC" in run["summary"]["sla"]["detail"]


def test_limits_use_what_was_measured_once_all_users_were_there(
    admin_client: httpx.Client,
) -> None:
    rule = {
        "name": "Fast enough",
        "metric": "p95",
        "operator": "lt",
        "threshold": 60,
        "unit": "s",
        "severity": "ERROR",
    }
    test_id = _short_test(admin_client, seconds=30, users=6, ramp=12, rules=[rule])
    run_id = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
    ended = _await_status(admin_client, run_id, TERMINAL, timeout=240)
    assert ended["status"] == "COMPLETED", ended

    whole = admin_client.get(f"/api/v1/runs/{run_id}/metrics").json()
    steady = whole["steady"]
    assert 12 <= steady["leftOutSeconds"] < 12 + 5 + 5, steady
    assert 0 < steady["overall"]["count"] < whole["overall"]["count"]
    # More users ask for more.
    assert steady["overall"]["throughput"] > whole["overall"]["throughput"]
    summary = admin_client.get(f"/api/v1/runs/{run_id}").json()["summary"]
    [judged] = summary["sla"]["rules"]
    assert judged["actual"] == steady["overall"]["p95"]
    assert judged["wholeRun"] is False
    assert not {"stretches", "steadyStretches"} & summary.keys()
