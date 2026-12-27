"""The plans of the guide, run as the guide says, by JMeter itself."""

import uuid
from typing import Any

import httpx
import pytest

from tests.integration.test_load_shapes import _engine_said
from tests.integration.test_load_shapes import _test as _shop_test
from tests.integration.test_run_execution import TERMINAL, _await_status

pytestmark = pytest.mark.integration

STEPS = {
    "first": ["Products"],
    "journey": ["Sign in", "Products", "Order", "Buy something"],
    "rate": ["Products"],
}


def _test(client: httpx.Client, plan: str, **load: Any) -> tuple[str, str]:
    mark = uuid.uuid4().hex[:8]
    pool = client.post(
        "/api/v1/generator-pools",
        json={
            "name": f"guide-{mark}",
            "runtime": "docker",
            "config": {"image": "ghcr.io/ultron13/generator:dev", "cpuLimit": 1},
            "maxGenerators": 2,
            "maxVusPerGenerator": 50,
        },
    ).json()["id"]
    project = client.post(
        "/api/v1/projects", json={"name": "Guide", "projectKey": f"G{mark.upper()}"}
    ).json()["id"]
    repo = client.post(
        f"/api/v1/projects/{project}/script-repos",
        json={
            "name": "examples",
            "repoUrl": "http://script-fixture/public/examples.git",
            "planPath": f"perf/{plan}.jmx",
        },
    ).json()["id"]
    users = load.pop("users")
    made = client.post(
        f"/api/v1/projects/{project}/tests",
        json={
            "name": plan,
            "configuration": {"virtualUsers": users, "generatorPoolId": pool, **load},
            "plans": [{"scriptRepoId": repo, "virtualUsers": users}],
            "slaRules": [
                {"name": "Works", "metric": "error_rate", "operator": "lt", "threshold": 1}
                | {"unit": "%"}
            ],
        },
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"]), str(repo)


def _run(client: httpx.Client, test_id: str, **body: Any) -> str:
    started = client.post(f"/api/v1/tests/{test_id}/runs", json=body)
    assert started.status_code == 201, started.text
    run_id = str(started.json()["id"])
    ended = _await_status(client, run_id, TERMINAL, timeout=240)
    assert ended["status"] == "COMPLETED", (ended, _engine_said(client, run_id))
    assert client.get(f"/api/v1/runs/{run_id}").json()["slaResult"] == "PASS"
    return run_id


def _counted(client: httpx.Client, run_id: str) -> dict[str, dict[str, Any]]:
    found = client.get(f"/api/v1/runs/{run_id}/metrics").json()["transactions"]
    return {item["transaction"]: item for item in found}


@pytest.mark.parametrize("plan", STEPS)
def test_a_plan_of_the_guide_is_clean_and_goes_through(
    plan: str, admin_client: httpx.Client
) -> None:
    load: dict[str, Any] = {"users": 5, "durationSeconds": 20}
    if plan == "rate":
        load["arrivals"] = [{"seconds": 20, "perSecond": 5}]
    test_id, repo_id = _test(admin_client, plan, **load)

    verified = admin_client.post(f"/api/v1/script-repos/{repo_id}/verify").json()
    assert {item["code"] for item in verified["findings"]} == {"TARGET_UNRESOLVED"}
    validated = admin_client.post(f"/api/v1/tests/{test_id}/validate").json()
    assert validated["ok"] and validated["advice"] == [], validated

    checked = _run(admin_client, test_id, check=True)
    report = admin_client.get(f"/api/v1/runs/{checked}/check").json()
    assert (report["failed"], report["finished"]) == (0, True), report
    assert [step["name"] for step in report["steps"]] == STEPS[plan]


def test_the_guide_s_arithmetic_holds(admin_client: httpx.Client) -> None:
    """Users divided by the answer and the pause: 20 of them, two seconds, 50 ms."""
    test_id, _ = _test(admin_client, "first", users=20, durationSeconds=40)
    products = _counted(admin_client, _run(admin_client, test_id))["Products"]
    expected = 20 / 2.05
    assert products["throughput"] == pytest.approx(expected, rel=0.15)


def test_everybody_signs_in_once_as_somebody_else_and_no_pause_is_counted(
    admin_client: httpx.Client,
) -> None:
    # In two generators, which have to share the accounts out.
    test_id, _ = _test(admin_client, "journey", users=20, durationSeconds=30)
    found = _counted(admin_client, _run(admin_client, test_id))
    assert found["Sign in"]["count"] == 20
    assert found["Order"]["count"] > 40
    # Two requests of at most 80 and 250 ms, and two pauses of a second at least.
    assert found["Buy something"]["p50"] < 1000


def test_a_pause_that_is_counted_is_said_and_is_really_in_the_time(
    admin_client: httpx.Client,
) -> None:
    """Two pauses of 300 ms. What the advice claims of JMeter, asked of JMeter."""
    extra = {}
    for ref in ("main", "paused"):
        test_id = _shop_test(admin_client, None, users=5, each=5, ref=ref)
        advice = admin_client.post(f"/api/v1/tests/{test_id}/validate").json()["advice"]
        assert [item["code"] for item in advice] == (["PAUSE_COUNTED"] if ref == "paused" else [])
        run_id = str(admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])
        _await_status(admin_client, run_id, TERMINAL, timeout=240)
        found = _counted(admin_client, run_id)
        requests = found["Browse"]["mean"] + found["Checkout"]["mean"]
        extra[ref] = found["Checkout journey"]["mean"] - requests
    assert extra["main"] == pytest.approx(0, abs=60)
    assert extra["paused"] == pytest.approx(600, abs=90)
