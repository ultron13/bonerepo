"""The command a pipeline runs, as a process, against the real stack."""

import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import httpx
import pytest

from tests.integration.conftest import API_URL
from tests.integration.test_run_execution import _await_status, _short_test

pytestmark = pytest.mark.integration


@pytest.fixture
def key(admin_client: httpx.Client) -> Iterator[str]:
    """Exactly the scopes the guide tells people to give one."""
    created = admin_client.post(
        "/api/v1/api-keys",
        json={
            "name": f"cli-{uuid.uuid4().hex[:6]}",
            "scopes": ["project.read", "test.read", "test.execute"],
        },
    ).json()
    yield created["secret"]
    admin_client.delete(f"/api/v1/api-keys/{created['id']}")


def _command(*arguments: str) -> list[str]:
    return [sys.executable, "-m", "plimsoll_cli.main", *arguments]


def _environment(key: str) -> dict[str, str]:
    return {**os.environ, "PLIMSOLL_URL": API_URL, "PLIMSOLL_API_KEY": key}


def _plimsoll(key: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own command
        _command(*arguments),
        env=_environment(key),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def _limit(client: httpx.Client, test_id: str, **rule: Any) -> None:
    version = client.get(f"/api/v1/tests/{test_id}").json()["version"]
    answer = client.patch(
        f"/api/v1/tests/{test_id}",
        json={
            "version": version,
            "slaRules": [{"metric": "p95", "operator": "lt", "unit": "ms", **rule}],
        },
    )
    assert answer.status_code == 200, answer.text


def test_a_run_that_keeps_its_limits_and_one_that_does_not(
    admin_client: httpx.Client, key: str, tmp_path: Path
) -> None:
    test_id = _short_test(admin_client, seconds=10)
    _limit(admin_client, test_id, name="answers", threshold=60_000)
    passed = _plimsoll(key, "test", "run", test_id, "--wait")
    assert passed.returncode == 0, passed.stdout + passed.stderr

    # By name this time, and against a limit nothing can keep.
    _limit(admin_client, test_id, name="impossible", threshold=0.001)
    test = admin_client.get(f"/api/v1/tests/{test_id}").json()
    project = admin_client.get(f"/api/v1/projects/{test['projectId']}").json()
    report = tmp_path / "plimsoll.xml"
    broken = _plimsoll(
        key, "test", "run", f"{project['projectKey']}/{test['name']}", "--wait",
        "--junit", str(report),
    )  # fmt: skip
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert "BROKEN   impossible" in broken.stdout
    root = ElementTree.parse(report).getroot()  # noqa: S314 - written by us
    assert (root.get("failures"), root.get("errors")) == ("1", "0")
    assert key not in passed.stdout + broken.stdout + broken.stderr


def test_a_limit_nothing_was_measured_against_is_not_called_slow(
    admin_client: httpx.Client, key: str
) -> None:
    test_id = _short_test(admin_client, seconds=10)
    _limit(admin_client, test_id, name="unseen", threshold=100, entity="Nobody calls this")
    ended = _plimsoll(key, "test", "run", test_id, "--wait")
    assert ended.returncode == 4, ended.stdout + ended.stderr


def test_a_test_that_may_not_run_and_a_key_that_is_wrong(
    admin_client: httpx.Client, key: str
) -> None:
    test_id = _short_test(admin_client)
    assert _plimsoll("plim_test_wrong", "test", "run", test_id, "--wait").returncode == 3
    assert _plimsoll(key, "test", "run", str(uuid.uuid4()), "--wait").returncode == 3


def test_a_cancelled_build_leaves_no_load_running(admin_client: httpx.Client, key: str) -> None:
    test_id = _short_test(admin_client, seconds=120)
    process = subprocess.Popen(  # noqa: S603 - our own command
        _command("test", "run", test_id, "--wait"),
        env=_environment(key),
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    run_id = process.stdout.readline().rsplit(" ", 1)[-1].strip()
    _await_status(admin_client, run_id, {"RUNNING"})

    process.send_signal(signal.SIGTERM)
    asked = time.monotonic()
    said = process.stdout.read()
    assert process.wait(timeout=10) == 128 + signal.SIGTERM
    # A CI system kills what is still there seconds later.
    assert time.monotonic() - asked < 7
    assert "was cancelled" in said
    assert _await_status(admin_client, run_id, {"CANCELLED"})


def test_a_target_that_keeps_failing_is_left_alone_and_blamed(
    admin_client: httpx.Client, key: str
) -> None:
    """Two minutes of load are asked for and the target answers none of it. It
    has no limits, so nothing but this could fail it."""
    test_id = _short_test(admin_client, seconds=120)
    test = admin_client.get(f"/api/v1/tests/{test_id}").json()
    assert test["configuration"]["stopOnErrorsPercent"] == 50, "on unless turned off"
    changed = admin_client.patch(
        f"/api/v1/tests/{test_id}",
        json={
            "version": test["version"],
            "configuration": {**test["configuration"], "stopOnErrorsSeconds": 10},
            "plans": [{**test["plans"][0], "pinnedRef": "failing"}],
        },
    )
    assert changed.status_code == 200, changed.text

    ended = _plimsoll(key, "test", "run", test_id, "--wait")
    assert ended.returncode == 1, ended.stdout + ended.stderr
    assert "Stopped early: 100% of requests failed" in ended.stdout

    run = admin_client.get(f"/api/v1/projects/{test['projectId']}/runs").json()["items"][0]
    run = admin_client.get(f"/api/v1/runs/{run['id']}").json()
    assert (run["status"], run["slaResult"]) == ("COMPLETED", "FAIL")
    assert run["summary"]["reason"].startswith("Stopped early")
    began, over = (datetime.fromisoformat(run[at]) for at in ("startedAt", "endedAt"))
    assert (over - began).total_seconds() < 90
    # What it did measure is kept, and so are the raw results.
    metrics = admin_client.get(f"/api/v1/runs/{run['id']}/metrics").json()
    assert metrics["totalErrors"] == metrics["totalSamples"] > 0
    assert admin_client.get(f"/api/v1/runs/{run['id']}/artifacts").json()["items"]


def test_an_early_stop_that_is_turned_off_stays_off(admin_client: httpx.Client) -> None:
    test_id = _short_test(admin_client)
    test = admin_client.get(f"/api/v1/tests/{test_id}").json()
    changed = admin_client.patch(
        f"/api/v1/tests/{test_id}",
        json={
            "version": test["version"],
            "configuration": {**test["configuration"], "stopOnErrorsPercent": None},
        },
    ).json()
    assert changed["configuration"]["stopOnErrorsPercent"] is None
    run = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()
    assert run["configurationSnapshot"]["workload"]["stopOnErrorsPercent"] is None
    admin_client.post(f"/api/v1/runs/{run['id']}/cancel")
