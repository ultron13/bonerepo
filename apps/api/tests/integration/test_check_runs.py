"""One user, once through a plan, and what is told about it."""

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest
import websockets

from plimsoll_api.security.tokens import issue_agent_token
from plimsoll_api.seed import DEMO_API_TOKEN
from tests.integration.test_agent_channel import _open
from tests.integration.test_load_shapes import _engine_said, _test
from tests.integration.test_run_execution import TERMINAL, _await_status

pytestmark = pytest.mark.integration


def _check(client: httpx.Client, test_id: str) -> dict[str, Any]:
    started = client.post(f"/api/v1/tests/{test_id}/runs", json={"check": True})
    assert started.status_code == 201, started.text
    ended = _await_status(client, started.json()["id"], TERMINAL, timeout=180)
    assert ended["status"] == "COMPLETED", (ended, _engine_said(client, ended["id"]))
    run: dict[str, Any] = client.get(f"/api/v1/runs/{ended['id']}").json()
    return run


def _files(client: httpx.Client, run_id: str) -> dict[str, str]:
    listed = client.get(f"/api/v1/runs/{run_id}/artifacts").json()["items"]
    texts = {}
    for name in [item["name"] for item in listed]:
        link = client.get(
            f"/api/v1/runs/{run_id}/artifacts/{name}", headers={"accept": "application/json"}
        ).json()["url"]
        texts[name] = httpx.get(link).text
    return texts


def test_an_assertion_that_fails_is_explained_and_nothing_secret_is_told(
    admin_client: httpx.Client,
) -> None:
    # Five users in two generators, for a load test. A check is one.
    test_id = _test(admin_client, None, users=5, each=3, ref="asserting")
    ended = _check(admin_client, test_id)
    assert ended["check"] is True
    assert ended["slaResult"] == "FAIL"
    assert ended["configurationSnapshot"]["generators"] == [{"ordinal": 0, "users": 1}]

    report = admin_client.get(f"/api/v1/runs/{ended['id']}/check").json()
    assert report["finished"], _engine_said(admin_client, ended["id"])
    [browse] = [step for step in report["steps"] if step["name"] == "Browse"]
    assert not browse["ok"]
    [problem] = browse["problems"]
    assert problem["name"] == "Sold out is said"
    assert "sold out" in problem["message"]
    assert '"status":"ok"' in browse["responseBody"].replace(" ", "")
    assert browse["method"] == "GET"
    assert "for=[API_TOKEN]" in browse["url"]
    assert "password=[hidden]" in browse["url"]

    # Nor in any file it left. What was recorded in full is not among them.
    files = _files(admin_client, ended["id"])
    assert sorted(files) == ["check.json", "jmeter.log", "results.jtl"]
    assert DEMO_API_TOKEN not in "".join(files.values())
    assert "-password" not in files["check.json"]

    # No load, so nothing to hold another run against.
    refused = admin_client.put(
        f"/api/v1/tests/{test_id}/baseline", json={"runId": ended["id"], "tolerancePercent": 10}
    )
    assert refused.status_code == 422, refused.text
    assert "was a check" in refused.text


def test_a_plan_for_a_rate_is_gone_through_once_too(admin_client: httpx.Client) -> None:
    test_id = _test(admin_client, [{"seconds": 60, "perSecond": 50}], users=500, each=500)
    ended = _check(admin_client, test_id)
    assert ended["slaResult"] == "PASS", ended
    report = admin_client.get(f"/api/v1/runs/{ended['id']}/check").json()
    assert (report["failed"], report["finished"]) == (0, True)
    assert [step["name"] for step in report["steps"]].count("Browse") == 1


async def test_only_a_check_has_a_report_and_an_old_generator_makes_none(
    admin_client: httpx.Client, admin_org: uuid.UUID
) -> None:
    """An old one would send the whole load at a plan nobody has tried."""
    test_id = await asyncio.to_thread(_test, admin_client, None, users=1, each=1, ref="asserting")
    run_path = f"/api/v1/tests/{test_id}/runs"
    load = (await asyncio.to_thread(admin_client.post, run_path)).json()["id"]
    checking = (
        await asyncio.to_thread(lambda: admin_client.post(run_path, json={"check": True}))
    ).json()["id"]
    try:
        for run_id, said in ((load, "was not a check"), (checking, "left no report")):
            answer = await asyncio.to_thread(admin_client.get, f"/api/v1/runs/{run_id}/check")
            assert answer.status_code == 404
            assert said in answer.text
        token = issue_agent_token(uuid.UUID(checking), ordinal=0, org_id=admin_org, ttl_seconds=300)
        socket = await _open(uuid.UUID(checking), token)
        await socket.send(json.dumps({"type": "register", "ordinal": 0, "version": "0.1.5"}))
        with pytest.raises(websockets.ConnectionClosed, match="4404"):
            await socket.recv()
        status = await asyncio.to_thread(admin_client.get, f"/api/v1/runs/{checking}/status")
        details = [generator["detail"] for generator in status.json()["generators"]]
        assert details == [
            "This generator image is too old to check a plan. Point the pool at the image of "
            "this version."
        ]
    finally:
        for run_id in (load, checking):
            await asyncio.to_thread(admin_client.post, f"/api/v1/runs/{run_id}/cancel")
