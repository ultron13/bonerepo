"""One run is chosen, and the next is held against it."""

import uuid
from typing import Any

import httpx
import pytest

from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

pytestmark = pytest.mark.integration


def _run(client: httpx.Client, test_id: str) -> dict[str, Any]:
    run_id = str(client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])
    assert _await_status(client, run_id, TERMINAL, timeout=300)["status"] == "COMPLETED"
    return dict(client.get(f"/api/v1/runs/{run_id}").json())


def test_a_run_is_held_against_the_one_that_was_chosen(admin_client: httpx.Client) -> None:
    test_id = _short_test(admin_client, seconds=20, users=4)
    first = _run(admin_client, test_id)
    assert admin_client.get(f"/api/v1/tests/{test_id}/baseline").json() is None
    assert admin_client.get(f"/api/v1/runs/{first['id']}/comparison").json() is None

    chosen = admin_client.put(
        f"/api/v1/tests/{test_id}/baseline",
        # Very tolerant: a demo of a few seconds, on whatever machine this is.
        json={"runId": first["id"], "tolerancePercent": 100, "gate": True},
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["runNumber"] == first["runNumber"]

    second = _run(admin_client, test_id)
    # Pinned, so that choosing another later does not change what this one meant.
    assert second["configurationSnapshot"]["baseline"]["runId"] == first["id"]
    kept = admin_client.get(f"/api/v1/runs/{second['id']}/comparison").json()
    assert kept["baselineRunNumber"] == first["runNumber"]
    assert {"p95", "error_rate", "throughput"} <= {
        metric["metric"] for metric in kept["overall"]["metrics"]
    }
    [rule] = [r for r in second["summary"]["sla"]["rules"] if r["metric"] == "baseline"]
    assert rule["name"] == f"No worse than run {first['runNumber']}"
    assert rule["verdict"] in {"PASS", "FAIL"}

    # Four users for a few seconds, so as few as they were, they are compared.
    assert kept["verdict"] != "TOO_FEW"

    # Any two, asked for by hand, and the bulk of neither sent with the run.
    asked = admin_client.get(f"/api/v1/runs/{first['id']}/comparison?with={second['id']}").json()
    assert asked["baselineRunId"] == second["id"]
    assert "stretches" not in second["summary"]

    assert admin_client.delete(f"/api/v1/tests/{test_id}/baseline").status_code == 204
    assert admin_client.get(f"/api/v1/tests/{test_id}/baseline").json() is None
    actions = [
        item["action"] for item in admin_client.get("/api/v1/audit-logs?limit=50").json()["items"]
    ]
    assert {"baseline.chosen", "baseline.removed"} <= set(actions)


def test_what_cannot_be_a_baseline(
    admin_client: httpx.Client, viewer_client: httpx.Client, completed_run: str
) -> None:
    run = admin_client.get(f"/api/v1/runs/{completed_run}").json()
    own = f"/api/v1/tests/{run['performanceTestId']}/baseline"
    body = {"runId": completed_run}

    other = _short_test(admin_client)
    refused = admin_client.put(f"/api/v1/tests/{other}/baseline", json=body)
    assert refused.status_code == 422
    assert "another test" in refused.json()["error"]["message"]
    assert admin_client.put(own, json={"runId": str(uuid.uuid4())}).status_code == 404
    assert admin_client.put(own, json={**body, "tolerancePercent": 0}).status_code == 422
    # Reading it is for everybody. Moving it changes what passes.
    assert viewer_client.put(own, json=body).status_code == 403
    assert viewer_client.delete(own).status_code == 403
    assert viewer_client.get(own).status_code == 200
