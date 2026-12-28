"""The command against a control plane made of a list of answers."""

from __future__ import annotations

import json
import signal
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import httpx
import pytest

from plimsoll_api.services.sla import evaluate
from plimsoll_cli import main as cli
from plimsoll_cli.api import Api, ApiError, ConfigurationError, Unreachable, checked_url
from plimsoll_cli.junit import render
from plimsoll_cli.outcome import Exit, Outcome, Rule, judge
from plimsoll_contracts.api_keys import ApiKeyResponse
from plimsoll_contracts.errors import HTTP_STATUS_FOR_CODE, ErrorCode, ErrorEnvelope
from plimsoll_contracts.performance_tests import SlaRuleSpec
from plimsoll_contracts.results import RunMetricsResponse, TransactionSummary
from plimsoll_contracts.runs import TERMINAL_RUN_STATUSES, RunResponse, RunStatus

TEST_ID = str(uuid.uuid4())
RUN_ID = str(uuid.uuid4())
KEY = "plim_live_a-key-that-must-not-be-printed"


def _run(status: str = "COMPLETED", **changes: Any) -> dict[str, Any]:
    """Built from the contract, so a renamed field breaks these tests and not
    somebody's pipeline."""
    fields: dict[str, Any] = {
        "id": RUN_ID,
        "project_id": uuid.uuid4(),
        "performance_test_id": TEST_ID,
        "run_number": 12,
        "status": status,
        "trigger_source": "API",
        "degraded": False,
        "started_at": "2026-12-23T10:00:00Z",
        "ended_at": "2026-12-23T10:01:30Z",
        "created_at": "2026-12-23T09:59:00Z",
        "configuration_snapshot": {},
        "summary": {"sla": {"detail": "", "rules": []}},
        "sla_result": "PASS",
        **changes,
    }
    return RunResponse(**fields).model_dump(mode="json")


def _rules(*verdicts: str, detail: str = "") -> dict[str, Any]:
    return {
        "sla": {
            "detail": detail,
            "rules": [{"name": f"limit {v}", "verdict": v, "detail": "why"} for v in verdicts],
        }
    }


def _refusal(
    code: ErrorCode, message: str, details: dict[str, Any] | None = None
) -> httpx.Response:
    envelope = ErrorEnvelope.of(code, message, "req", details)
    return httpx.Response(HTTP_STATUS_FOR_CODE[code], json=envelope.model_dump(mode="json"))


Answers = Mapping[str, Sequence[httpx.Response | Exception]]


class Plane:
    """Answers by method and path; the last answer to a path is repeated."""

    def __init__(self, answers: Answers) -> None:
        self.answers = {path: list(given) for path, given in answers.items()}
        self.on_sleep: Callable[[], None] = lambda: None
        self.seen: list[httpx.Request] = []
        self.now = 0.0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        waiting = self.answers[f"{request.method} {request.url.path.removeprefix('/api/v1/')}"]
        answer = waiting.pop(0) if len(waiting) > 1 else waiting[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(
            answer.status_code, content=answer.content, headers=dict(answer.headers)
        )

    def sleep(self, seconds: float) -> None:
        self.on_sleep()
        self.now += seconds

    def calls(self, start: str) -> int:
        return sum(f"{r.method} {r.url.path}".startswith(start) for r in self.seen)

    def api(self) -> Api:
        return Api(
            "https://plimsoll.test",
            KEY,
            transport=httpx.MockTransport(self),
            sleep=self.sleep,
            clock=lambda: self.now,
        )


def _ok(body: Any) -> httpx.Response:
    return httpx.Response(200, json=body)


def _status(status: str) -> httpx.Response:
    return _ok({"id": RUN_ID, "status": status, "degraded": False, "generators": []})


def _plane(finished: dict[str, Any], changes: Answers | None = None) -> Plane:
    return Plane(
        {
            f"GET tests/{TEST_ID}": [_ok({"id": TEST_ID, "name": "Checkout"})],
            f"POST tests/{TEST_ID}/runs": [_ok(_run("QUEUED", sla_result=None))],
            f"GET runs/{RUN_ID}/status": [
                _status("QUEUED"),
                _status("RUNNING"),
                _status(finished["status"]),
            ],
            f"GET runs/{RUN_ID}": [_ok(finished)],
            f"POST runs/{RUN_ID}/cancel": [_ok(_run("STOPPING"))],
            # What 0.1.1 says, which cannot describe a key.
            "GET api-keys/current": [httpx.Response(405)],
            **(changes or {}),
        }
    )


def _key(left: timedelta | None, *, soon: bool) -> httpx.Response:
    now = datetime.now(UTC)
    described = ApiKeyResponse(
        id=uuid.uuid4(),
        name="shop\npipeline",
        prefix="plim_live_abcdef",
        scopes=["test.read"],
        project_ids=None,
        last_used_at=None,
        expires_at=now + left if left is not None else None,
        created_at=now - timedelta(days=300),
        expiring_soon=soon,
    )
    return _ok(described.model_dump(mode="json"))


@pytest.fixture
def invoke(monkeypatch: pytest.MonkeyPatch) -> Callable[..., int]:
    def run(plane: Plane, *arguments: str) -> int:
        monkeypatch.setenv("PLIMSOLL_URL", "https://plimsoll.test")
        monkeypatch.setenv("PLIMSOLL_API_KEY", KEY)
        monkeypatch.setattr(cli, "Api", lambda url, key: plane.api())
        real = cli.follow
        monkeypatch.setattr(
            cli,
            "follow",
            lambda api, run_id, timeout: real(
                api, run_id, timeout=timeout, sleep=plane.sleep, clock=lambda: plane.now
            ),
        )
        before = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
        try:
            return cli.main(list(arguments))
        finally:
            for caught, handler in before.items():
                signal.signal(caught, handler)

    return run


# ---- what a result means


@pytest.mark.parametrize(
    ("run", "code"),
    [
        (_run(summary=_rules("PASS")), Exit.PASSED),
        (_run(), Exit.PASSED),
        (_run(sla_result="WARNING", summary=_rules("PASS", "WARNING")), Exit.PASSED),
        (_run(sla_result="FAIL", summary=_rules("PASS", "FAIL")), Exit.BROKE_A_LIMIT),
        # Broken is broken, even with less load than was planned.
        (_run(sla_result="FAIL", summary=_rules("FAIL"), degraded=True), Exit.BROKE_A_LIMIT),
        (_run(sla_result="FAIL", summary=_rules("PASS", "SKIPPED")), Exit.INCONCLUSIVE),
        (_run(sla_result="FAIL"), Exit.INCONCLUSIVE),
        (_run(sla_result="WARNING", summary=_rules("PASS"), degraded=True), Exit.INCONCLUSIVE),
        (_run(sla_result=None), Exit.INCONCLUSIVE),
        (_run(sla_result="SOMETHING_NEW"), Exit.INCONCLUSIVE),
        # The generators were the limit. Whose slowness that was nobody can say.
        (
            _run(sla_result="INCONCLUSIVE", summary=_rules("FAIL"), degraded=True),
            Exit.INCONCLUSIVE,
        ),
        (_run("CANCELLED", sla_result=None, summary=None), Exit.INCONCLUSIVE),
        (_run("FAILED", sla_result=None, summary={"reason": "no disk"}), Exit.COULD_NOT_RUN),
        (_run("FAILED", sla_result=None, summary=None), Exit.COULD_NOT_RUN),
    ],
)
def test_each_ending_has_its_own_exit_code(run: dict[str, Any], code: Exit) -> None:
    assert judge(run).code is code


def test_a_limit_that_the_generators_broke_is_not_a_failure_in_the_report() -> None:
    summary = _rules("PASS", "FAIL", detail="Too little processor: generator 1.")
    outcome = judge(_run(sla_result="INCONCLUSIVE", summary=summary, degraded=True))
    assert outcome.reason == "Too little processor: generator 1."
    totals = ElementTree.fromstring(render("Checkout", outcome, None)).attrib  # noqa: S314
    assert (totals["failures"], totals["errors"], totals["skipped"]) == ("0", "1", "1")


def test_the_reason_a_run_failed_is_passed_on() -> None:
    run = _run("FAILED", summary={"reason": "The image could not be pulled."})
    assert "The image could not be pulled." in judge(run).reason


def test_it_reads_the_verdict_the_server_really_writes() -> None:
    """Both ends in one process, so neither can change its mind alone."""
    rule = SlaRuleSpec(name="fast", metric="p95", operator="lt", threshold=100, unit="ms")
    unseen = rule.model_copy(update={"name": "unseen", "entity": "Nobody called this"})
    overall = TransactionSummary(
        transaction="all", count=10, error_count=0, error_rate=0.0, min=1, max=900,
        mean=300.0, p50=200, p90=400, p95=500, p99=900, throughput=1.0,
    )  # fmt: skip
    metrics = RunMetricsResponse(
        run_id=uuid.uuid4(), total_samples=10, total_errors=0, transactions=[], overall=overall
    )

    def ended(rules: list[SlaRuleSpec]) -> Exit:
        result = evaluate(rules, metrics, degraded=False)
        summary = {
            "sla": {
                "detail": result.detail,
                "rules": [
                    {"name": r.name, "verdict": r.verdict.name, "detail": r.detail}
                    for r in result.rules
                ],
            }
        }
        return judge(_run(summary=summary, sla_result=result.outcome.name)).code

    assert ended([rule]) is Exit.BROKE_A_LIMIT
    assert ended([unseen]) is Exit.INCONCLUSIVE
    assert ended([rule.model_copy(update={"threshold": 1000})]) is Exit.PASSED
    assert cli.FINISHED == TERMINAL_RUN_STATUSES
    assert {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED} == cli.FINISHED


# ---- the command


def test_it_starts_waits_and_passes(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    plane = _plane(_run(summary=_rules("PASS")))
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 0
    printed = capsys.readouterr()
    assert "Started run #12 of Checkout" in printed.out
    assert KEY not in printed.out + printed.err
    assert plane.calls("POST") == 1


def test_a_broken_limit_is_exit_1_and_says_which(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    plane = _plane(_run(sla_result="FAIL", summary=_rules("PASS", "FAIL")))
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 1
    assert "BROKEN   limit FAIL: why" in capsys.readouterr().out


def test_without_wait_it_starts_and_leaves(invoke: Callable[..., int]) -> None:
    plane = _plane(_run())
    assert invoke(plane, "test", "run", TEST_ID) == 0
    assert plane.calls("GET /api/v1/runs") == 0


def test_a_test_that_cannot_run_names_every_failing_check(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    checks = [
        {"code": "TARGET_ALLOWED", "status": "FAIL", "detail": "shop.test is not allowed."},
        {"code": "PLAN_PARSES", "status": "PASS", "detail": ""},
    ]
    no = _refusal(ErrorCode.TEST_NOT_RUNNABLE, "This test cannot run yet.", {"checks": checks})
    plane = _plane(_run(), {f"POST tests/{TEST_ID}/runs": [no]})
    report = tmp_path / "new" / "report.xml"
    assert invoke(plane, "test", "run", TEST_ID, "--wait", "--junit", str(report)) == 3
    printed = capsys.readouterr().out
    assert "TARGET_ALLOWED: shop.test is not allowed." in printed
    assert "PLAN_PARSES" not in printed
    assert ElementTree.parse(report).getroot().get("errors") == "1"  # noqa: S314 - ours


def test_a_lost_answer_is_asked_for_again_under_the_same_key(invoke: Callable[..., int]) -> None:
    """Or a dropped connection would start a second load test."""
    path = f"POST tests/{TEST_ID}/runs"
    busy = httpx.Response(409, json={"error": {}}, headers={"Retry-After": "2"})
    started = _ok(_run("QUEUED"))
    plane = _plane(_run(), {path: [httpx.ReadTimeout("slow"), busy, started]})
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 0
    keys = {r.headers["Idempotency-Key"] for r in plane.seen if r.method == "POST"}
    assert len(keys) == 1 and plane.calls("POST") == 3


def test_when_the_start_is_never_answered_it_does_not_claim_nothing_ran(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    lost: list[httpx.Response | Exception] = [httpx.ReadTimeout("slow")]
    plane = _plane(_run(), {f"POST tests/{TEST_ID}/runs": lost})
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 4
    assert "may have started" in capsys.readouterr().out


def test_a_restart_of_the_control_plane_does_not_fail_the_build(
    invoke: Callable[..., int],
) -> None:
    away: list[httpx.Response | Exception] = [
        _status("RUNNING"),
        *[httpx.ConnectError("refused")] * 4,
        httpx.Response(503),
        _status("COMPLETED"),
    ]
    plane = _plane(_run(), {f"GET runs/{RUN_ID}/status": away})
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 0


def test_giving_up_stops_the_load(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    plane = _plane(_run(), {f"GET runs/{RUN_ID}/status": [_status("RUNNING")]})
    assert invoke(plane, "test", "run", TEST_ID, "--wait", "--timeout", "1") == 4
    assert plane.calls(f"POST /api/v1/runs/{RUN_ID}/cancel") == 1
    assert "was cancelled" in capsys.readouterr().out


def test_if_the_load_cannot_be_stopped_it_says_so(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    plane = _plane(
        _run(),
        {
            f"GET runs/{RUN_ID}/status": [_status("RUNNING")],
            f"POST runs/{RUN_ID}/cancel": [httpx.ConnectError("refused")],
        },
    )
    assert invoke(plane, "test", "run", TEST_ID, "--wait", "--timeout", "1") == 4
    assert "may still be sending load" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("command", "cancels"), [(("test", "run", TEST_ID, "--wait"), 1), (("run", "wait", RUN_ID), 0)]
)
def test_a_cancelled_build_stops_only_the_load_it_started(
    invoke: Callable[..., int], command: tuple[str, ...], cancels: int
) -> None:
    plane = _plane(_run(), {f"GET runs/{RUN_ID}/status": [_status("RUNNING")]})

    plane.on_sleep = lambda: signal.raise_signal(signal.SIGTERM)
    assert invoke(plane, *command) == 128 + signal.SIGTERM
    assert plane.calls(f"POST /api/v1/runs/{RUN_ID}/cancel") == cancels


def test_run_wait_gates_on_a_run_started_elsewhere(invoke: Callable[..., int]) -> None:
    plane = _plane(_run(sla_result="FAIL", summary=_rules("FAIL")))
    assert invoke(plane, "run", "wait", RUN_ID) == 1
    assert plane.calls("POST") == 0


@pytest.mark.parametrize(
    ("left", "said"),
    [
        (timedelta(days=12, hours=1), "in 12 days"),
        (timedelta(days=1, hours=1), "in 1 day,"),
        (timedelta(hours=3), "in less than a day"),
    ],
)
@pytest.mark.parametrize("command", [("test", "run", TEST_ID, "--wait"), ("run", "wait", RUN_ID)])
def test_a_key_about_to_expire_is_mentioned_and_changes_nothing(
    invoke: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    left: timedelta,
    said: str,
    command: tuple[str, ...],
) -> None:
    plane = _plane(_run(), {"GET api-keys/current": [_key(left, soon=True)]})
    assert invoke(plane, *command) == Exit.PASSED
    warnings = [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line]
    assert len(warnings) == 1
    assert said in warnings[0]


@pytest.mark.parametrize(
    "answer",
    [
        _key(None, soon=False),
        _key(timedelta(days=200), soon=False),
        httpx.Response(405),
        httpx.Response(503),
        httpx.Response(200, text="<html>"),
        _ok({"expiringSoon": True}),
        _ok([]),
        httpx.ConnectError("away"),
    ],
)
def test_nothing_about_the_key_can_stop_or_delay_a_build(
    invoke: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    answer: httpx.Response | Exception,
) -> None:
    plane = _plane(_run(), {"GET api-keys/current": [answer]})
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == Exit.PASSED
    assert "WARNING" not in capsys.readouterr().out
    assert plane.calls("GET /api/v1/api-keys/current") == 1


def test_a_name_from_the_server_cannot_start_a_line_in_the_build_log(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    summary = _rules("FAIL")
    summary["sla"]["rules"][0]["name"] = "x\n::set-env name=PATH::evil\x1b[2J"
    plane = _plane(_run(sla_result="FAIL", summary=summary))
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 1
    lines = capsys.readouterr().out.splitlines()
    assert not any(line.lstrip().startswith("::") for line in lines)
    assert not any("\x1b" in line for line in lines)


@pytest.mark.parametrize(
    "arguments",
    [
        ("test", "run", TEST_ID, "--junit", "x.xml"),
        ("test", "run", TEST_ID, "--wait", "--timeout", "0"),
        ("run", "wait", "not-an-id"),
        ("test", "run", TEST_ID, "--url", "http://plimsoll.example.com"),
    ],
)
def test_wrong_usage_is_exit_2_and_asks_for_nothing(
    invoke: Callable[..., int], arguments: tuple[str, ...]
) -> None:
    plane = _plane(_run())
    with pytest.raises(SystemExit) as stopped:
        invoke(plane, *arguments)
    assert stopped.value.code == 2
    assert plane.seen == []


def test_the_key_is_required(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PLIMSOLL_API_KEY", raising=False)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["test", "run", TEST_ID, "--url", "https://plimsoll.test"])
    assert stopped.value.code == 2
    assert "PLIMSOLL_API_KEY is not set" in capsys.readouterr().err


# ---- the client


def test_a_test_is_found_by_name_past_the_first_page() -> None:
    plane = Plane(
        {
            "GET projects": [
                _ok({"items": [{"id": "1", "projectKey": "OTHER"}], "nextCursor": "more"}),
                _ok({"items": [{"id": "2", "projectKey": "SHOP"}], "nextCursor": None}),
            ],
            "GET projects/2/tests": [
                _ok({"items": [{"id": TEST_ID, "name": "Pay / card"}], "nextCursor": None})
            ],
        }
    )
    assert plane.api().find_test("SHOP/Pay / card")["id"] == TEST_ID
    assert plane.seen[1].url.params["cursor"] == "more"


@pytest.mark.parametrize("wanted", ["Checkout", "SHOP/", "SHOP/Missing", "NONE/Checkout"])
def test_a_test_that_is_not_there_is_not_guessed_at(wanted: str) -> None:
    plane = Plane(
        {
            "GET projects": [_ok({"items": [{"id": "2", "projectKey": "SHOP"}]})],
            "GET projects/2/tests": [_ok({"items": [{"id": TEST_ID, "name": "Checkout"}]})],
        }
    )
    with pytest.raises(ConfigurationError):
        plane.api().find_test(wanted)


def test_a_refusal_is_not_retried_and_an_outage_is_not_retried_for_ever() -> None:
    plane = Plane({"GET a": [httpx.Response(500, json={})], "GET b": [httpx.Response(503)]})
    with pytest.raises(ApiError):
        plane.api().request("GET", "a")
    assert len(plane.seen) == 1
    with pytest.raises(Unreachable):
        plane.api().request("GET", "b", patience=60)
    assert plane.now <= 60


def test_the_key_does_not_follow_a_redirect() -> None:
    away = httpx.Response(302, headers={"Location": "https://elsewhere.test/"})
    plane = Plane({"GET a": [away]})
    with pytest.raises(ApiError, match="not as Plimsoll does"):
        plane.api().request("GET", "a")
    assert [r.url.host for r in plane.seen] == ["plimsoll.test"]


def test_a_page_that_is_not_plimsoll_is_said_to_be_that() -> None:
    plane = Plane({"GET a": [httpx.Response(200, text="<html>Sign in</html>")]})
    with pytest.raises(ApiError, match="not as Plimsoll does"):
        plane.api().request("GET", "a")


@pytest.mark.parametrize(
    "url",
    ["plimsoll.test", "ftp://a", "https://u:p@a", "http://plimsoll.test", "https://a:port"],
)
def test_an_address_that_would_leak_the_key_or_go_nowhere_is_refused(url: str) -> None:
    with pytest.raises(ConfigurationError):
        checked_url(url, insecure=False)


def test_plain_http_is_for_this_machine_or_on_request() -> None:
    assert checked_url("http://localhost:8000/", insecure=False) == "http://localhost:8000"
    assert checked_url("http://plimsoll.test", insecure=True) == "http://plimsoll.test"


# ---- the report


@pytest.mark.parametrize(
    ("code", "verdicts"),
    [
        (Exit.PASSED, ["PASS", "WARNING"]),
        (Exit.BROKE_A_LIMIT, ["PASS", "FAIL"]),
        (Exit.COULD_NOT_RUN, []),
        (Exit.INCONCLUSIVE, ["PASS", "SKIPPED"]),
    ],
)
def test_the_report_is_red_exactly_when_the_build_is(code: Exit, verdicts: list[str]) -> None:
    outcome = Outcome(code, "because", [Rule(v, v, "why") for v in verdicts])
    root = ElementTree.fromstring(render("Checkout", outcome, _run()))  # noqa: S314 - ours
    red = int(root.get("failures", "")) + int(root.get("errors", ""))
    assert (red > 0) is (code is not Exit.PASSED)
    assert root.get("tests") == str(len(root.findall(".//testcase"))) == str(len(verdicts) + 1)
    assert root.get("time") == "90"


def test_a_report_survives_whatever_is_in_a_name() -> None:
    outcome = Outcome(Exit.BROKE_A_LIMIT, "", [Rule('<a>\x00&\x1b"]]>', "FAIL", "\ud800 é")])
    root = ElementTree.fromstring(render("\x07Checkout", outcome, None))  # noqa: S314 - ours
    assert root.findall(".//testcase")[1].get("name") == '<a>?&?"]]>'
    assert json.dumps(root.get("failures")) == '"1"'


# ---- which commit


SHA = "a" * 40


def _at(ref: str | None) -> dict[str, Any]:
    plan = {"planPath": "perf/checkout.jmx", "commitSha": SHA, **({"ref": ref} if ref else {})}
    return {"configuration_snapshot": {"plans": [plan]}}


def test_the_commit_of_this_build_is_what_is_asked_for_and_said(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    start = {f"POST tests/{TEST_ID}/runs": [_ok(_run("QUEUED", sla_result=None, **_at(SHA)))]}
    plane = _plane(_run(), start)
    assert invoke(plane, "test", "run", TEST_ID, "--wait", "--ref", SHA) == 0
    [asked] = [r for r in plane.seen if r.url.path.endswith("/runs")]
    assert json.loads(asked.content) == {"ref": SHA}
    assert f"perf/checkout.jmx at commit {SHA}" in capsys.readouterr().out


def test_a_control_plane_that_ignores_the_commit_does_not_get_to_pass_it(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    start = {f"POST tests/{TEST_ID}/runs": [_ok(_run("QUEUED", sla_result=None, **_at(None)))]}
    plane = _plane(_run(), start)
    assert invoke(plane, "test", "run", TEST_ID, "--wait", "--ref", SHA) == 3
    assert plane.calls(f"POST /api/v1/runs/{RUN_ID}/cancel") == 1
    assert "too old for --ref" in capsys.readouterr().out


def test_an_unset_variable_is_not_the_usual_branch(invoke: Callable[..., int]) -> None:
    with pytest.raises(SystemExit) as refused:
        invoke(_plane(_run()), "test", "run", TEST_ID, "--ref", "")
    assert refused.value.code == 2


@pytest.mark.parametrize(
    ("second", "cancels", "said"),
    [
        (_ok(_run("QUEUED", sla_result=None)), 1, "was cancelled"),
        (_refusal(ErrorCode.TEST_NOT_RUNNABLE, "no"), 0, "No run was started"),
        (httpx.Response(503), 0, "would NOT be cancelled"),
    ],
)
def test_interrupted_while_starting_finds_the_run_and_stops_it(
    invoke: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    second: httpx.Response,
    cancels: int,
    said: str,
) -> None:
    """The build is aborted after the request left and before its answer came."""
    starts: list[httpx.Response | Exception] = [cli.Interrupted(signal.SIGTERM), second]
    plane = _plane(_run(), {f"POST tests/{TEST_ID}/runs": starts})
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 128 + signal.SIGTERM
    keys = {r.headers["Idempotency-Key"] for r in plane.seen if r.url.path.endswith("/runs")}
    assert len(keys) == 1, "asking with another key would start another run"
    assert plane.calls(f"POST /api/v1/runs/{RUN_ID}/cancel") == cancels
    assert said in capsys.readouterr().out


FOUND = {
    "total": 2,
    "failed": 1,
    "finished": False,
    "log": ["12:00 ERROR script\nbroke"],
    "steps": [
        {"name": "Open", "ok": True},
        {
            "name": "Log in",
            "ok": False,
            "code": "200",
            "message": "OK",
            "method": "POST",
            "url": "https://shop.test/login",
            "problems": [{"name": "Welcomes", "message": "expected /Welcome/"}],
        },
    ],
}


@pytest.mark.parametrize("there", [True, False])
def test_a_check_says_what_failed(
    there: bool, invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    answer = _ok(FOUND) if there else httpx.Response(404, json={})
    ended = _run(sla_result="FAIL", summary=_rules("FAIL"))
    plane = _plane(ended, {f"GET runs/{RUN_ID}/check": [answer]})
    # Whether or not it can be read, the result is the run's.
    assert invoke(plane, "test", "run", TEST_ID, "--check", "--wait") == 1
    [start] = [r for r in plane.seen if r.method == "POST"]
    assert json.loads(start.content) == {"check": True}
    said = capsys.readouterr().out
    if there:
        assert "FAILED   Log in: 200 OK" in said
        assert "POST https://shop.test/login" in said
        assert "Welcomes: expected /Welcome/" in said
        assert "did not get to the end" in said
        # A line of its own could be taken for a command.
        assert "ERROR script?broke" in said
        assert "Open" not in said
    else:
        assert "could not be read" in said


def test_advice_is_printed_before_the_load_and_changes_nothing(
    invoke: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    advice = [{"code": "NO_PAUSE", "message": 'Users of "Shop\nERROR" never pause.'}]
    plan = {"planPath": "shop.jmx", "commitSha": "a" * 40, "advice": advice}
    started = _run("QUEUED", sla_result=None, configuration_snapshot={"plans": [plan]})
    plane = _plane(_run(), {f"POST tests/{TEST_ID}/runs": [_ok(started)]})
    assert invoke(plane, "test", "run", TEST_ID, "--wait") == 0
    said = capsys.readouterr().out
    # The name is a stranger's. On a line of its own it could be taken for a command.
    assert 'advice: Users of "Shop?ERROR" never pause.' in said
