"""JMeter runs a disabled part that a Module Controller names.

That is why the checks read it: `test_plan_reading.py` has what they make of it.
"""

import httpx
import pytest

from tests.integration.test_load_shapes import _engine_said, _run, _test

pytestmark = pytest.mark.integration


def test_a_part_that_is_off_runs_where_it_is_named(admin_client: httpx.Client) -> None:
    test_id = _test(admin_client, None, users=2, each=2, ref="module")
    ended = _run(admin_client, test_id)
    assert ended["status"] == "COMPLETED", (ended, _engine_said(admin_client, ended["id"]))
    found = admin_client.get(f"/api/v1/runs/{ended['id']}/metrics").json()["transactions"]
    counted = {item["transaction"]: item["count"] for item in found}
    assert counted.keys() == {"Browse", "Checkout", "Checkout journey"}, counted
    assert counted["Browse"] > 0
