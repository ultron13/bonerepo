"""What a run leaves behind does not hold what it was given."""

from __future__ import annotations

import httpx
import pytest

from plimsoll_api.seed import DEMO_API_TOKEN
from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

pytestmark = pytest.mark.integration


def test_no_artifact_holds_a_stored_secret(admin_client: httpx.Client) -> None:
    """With the real engine, whose log is what used to give it away: JMeter
    writes down every property it is handed on its command line."""
    test_id = _short_test(admin_client, seconds=15, users=2)
    run_id = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
    final = _await_status(admin_client, run_id, TERMINAL, timeout=300)
    assert final["status"] == "COMPLETED", final

    files = {}
    for item in admin_client.get(f"/api/v1/runs/{run_id}/artifacts").json()["items"]:
        link = admin_client.get(
            f"/api/v1/runs/{run_id}/artifacts/{item['name']}",
            params={"generator": item["generator"]},
            headers={"accept": "application/json"},
        ).json()["url"]
        files[item["name"]] = httpx.get(link).text

    assert "Setting JMeter property: threads=" in files["jmeter.log"], "this is not JMeter's log"
    for name, text in files.items():
        assert DEMO_API_TOKEN not in text, f"{name} holds a stored secret"
