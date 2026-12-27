"""plimsoll -- start a load test from a pipeline and gate on the result."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn

from plimsoll_cli import junit
from plimsoll_cli.api import Api, ApiError, ConfigurationError, Unreachable, checked_url
from plimsoll_cli.outcome import Exit, Outcome, judge

POLL_SECONDS = 5.0
# How long the control plane may be away mid-run. Runs survive its restarts, so
# a build should too.
OUTAGE_SECONDS = 300.0
MOST_FAILURES = 20
FINISHED = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
MARKS = {"PASS": "ok     ", "WARNING": "warning", "FAIL": "BROKEN ", "SKIPPED": "no data"}

EXIT_CODES = """\
exit codes:
  0  passed, or started without --wait
  1  a limit was broken: look at the release
  2  the command was used wrongly
  3  the test could not run: look at the test, its target, or the key
  4  inconclusive: it ran, or may have, and proved nothing
"""


class Interrupted(Exception):
    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


def say(text: str) -> None:
    """Names come from the server. In a build log, a line break in one could
    begin a line the CI system takes for a command."""
    print("".join(char if char.isprintable() else "?" for char in text), flush=True)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="plimsoll",
        description=__doc__,
        epilog=EXIT_CODES + "\nThe API key is read from PLIMSOLL_API_KEY, never from an argument.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    connection = argparse.ArgumentParser(add_help=False)
    connection.add_argument(
        "--url", default=os.environ.get("PLIMSOLL_URL"), help="the API (or PLIMSOLL_URL)"
    )
    connection.add_argument(
        "--insecure-http", action="store_true", help="send the key over plain http"
    )
    waiting = argparse.ArgumentParser(add_help=False)
    waiting.add_argument("--junit", type=Path, metavar="FILE", help="write JUnit XML here")
    waiting.add_argument(
        "--timeout", type=_minutes, metavar="MINUTES", help="give up waiting after this long"
    )

    areas = root.add_subparsers(dest="area", required=True, metavar="{test,run}")
    test = areas.add_parser("test", help="work with a test").add_subparsers(
        dest="action", required=True
    )
    start = test.add_parser("run", parents=[connection, waiting], help="start a run of a test")
    start.add_argument("test", help='a test id, or "PROJECTKEY/Test name"')
    start.add_argument("--wait", action="store_true", help="wait, and exit with the result")
    start.add_argument(
        "--idempotency-key",
        metavar="KEY",
        help="the same key never starts a second run; use one that names this build",
    )
    start.add_argument(
        "--ref",
        type=_ref,
        metavar="REF",
        help="run the plan as it is at this commit, branch or tag; the test has to allow it",
    )
    start.add_argument(
        "--check",
        action="store_true",
        help="no load: one user, once through the plan, and say what failed",
    )
    run = areas.add_parser("run", help="work with a run").add_subparsers(
        dest="action", required=True
    )
    wait = run.add_parser(
        "wait", parents=[connection, waiting], help="wait for a run started elsewhere"
    )
    wait.add_argument("run", type=uuid.UUID, help="a run id")
    return root


def _ref(value: str) -> str:
    # An unset variable in a pipeline must not quietly mean "the usual one".
    if not value.strip():
        raise argparse.ArgumentTypeError("is empty; leave --ref out for the test's own")
    return value.strip()


def _minutes(value: str) -> float:
    minutes = float(value)
    if not 0 < minutes < float("inf"):
        raise argparse.ArgumentTypeError("must be more than 0")
    return minutes * 60


def follow(
    api: Api,
    run_id: str,
    *,
    timeout: float | None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any] | None:
    """The run once it has finished, or nothing if it took too long."""
    deadline = clock() + timeout if timeout is not None else float("inf")
    seen = ""
    while True:
        left = deadline - clock()
        if left <= 0:
            return None
        now = api.request("GET", f"runs/{run_id}/status", patience=min(OUTAGE_SECONDS, left))
        if now["status"] != seen:
            seen = now["status"]
            say(f"  {seen}")
        if seen in FINISHED:
            finished: dict[str, Any] = api.request("GET", f"runs/{run_id}", patience=OUTAGE_SECONDS)
            return finished
        sleep(min(POLL_SECONDS, max(0.0, deadline - clock())))


def refusal(error: ApiError) -> str:
    """Why the control plane said no, with every check that failed."""
    lines = [str(error)]
    if error.status == 401:
        lines.append("Check PLIMSOLL_API_KEY.")
    for check in error.details.get("checks") or []:
        if check.get("status") == "FAIL":
            lines.append(f"{check.get('code')}: {check.get('detail')}")
    return " ".join(lines)


def report(name: str, outcome: Outcome, run: dict[str, Any] | None, target: Path | None) -> int:
    for rule in outcome.rules:
        detail = f": {rule.detail}" if rule.detail else ""
        say(f"  {MARKS.get(rule.verdict, rule.verdict)}  {rule.name}{detail}")
    say(outcome.reason)
    if target is not None:
        try:
            junit.write(target, name, outcome, run)
        except OSError as exc:
            # The verdict matters more than the file it did not reach.
            say(f"Could not write {target}: {exc.strerror}")
    return int(outcome.code)


def warn_if_expiring(api: Api) -> None:
    """Never a reason to fail: an older control plane cannot say, and a build
    is not about its key."""
    try:
        key = api.own_key()
        if not key["expiringSoon"]:
            return
        name, expires = key["name"], datetime.fromisoformat(key["expiresAt"]).astimezone(UTC)
    except (ApiError, Unreachable, KeyError, TypeError, ValueError):
        return
    days = max(0, (expires - datetime.now(UTC)).days)
    left = {0: "in less than a day", 1: "in 1 day"}.get(days, f"in {days} days")
    say(
        f"WARNING: the API key {name!r} expires {left}, on {expires:%Y-%m-%d}. "
        "This pipeline stops working then, unless an administrator replaces the key."
    )


def say_what_failed(api: Api, run_id: str) -> None:
    """Never a reason to fail: the result is known without it."""
    try:
        found = api.request("GET", f"runs/{run_id}/check", patience=30)
        steps, log = found["steps"], found["log"]
        say(f"  {found['total']} requests, {found['failed']} failed")
        for step in [step for step in steps if not step["ok"]][:MOST_FAILURES]:
            say(f"  FAILED   {step['name']}: {step['code']} {step['message']}")
            if step["url"]:
                say(f"           {step['method']} {step['url']}")
            for problem in step["problems"]:
                say(f"           {problem['name']}: {problem['message']}")
        if not found["finished"]:
            say("  The user did not get to the end of the plan.")
        for line in log if found["failed"] or not found["total"] else []:
            say(f"  JMeter   {line}")
    except (ApiError, Unreachable, KeyError, TypeError):
        say("  What was said could not be read. It may be on the run's page.")


def abandon(api: Api, run_id: str) -> str:
    """Stop the load. Nobody is left watching it."""
    try:
        api.cancel(run_id)
    except (ApiError, Unreachable) as exc:
        return f"Run {run_id} could NOT be cancelled and may still be sending load. {exc}"
    return f"Run {run_id} was cancelled, so no load is left running."


def abandon_start(api: Api, test_id: str, key: str, ref: str | None, *, check: bool = False) -> str:
    """Interrupted before the answer. Asking again with the same key gives the
    run that was started, if one was, and that can be cancelled."""
    try:
        run = api.start(test_id, key, ref, check=check, patience=6, timeout=6)
    except ApiError:
        return "No run was started."
    except Unreachable:
        return "A run may have started, and would NOT be cancelled: check the list of runs."
    return abandon(api, run["id"])


def ran_something_else(run: dict[str, Any], ref: str) -> str | None:
    """A control plane from before --ref ignores it and runs the usual plan. A
    pass for that would be a pass for code nobody asked about."""
    plans = run["configurationSnapshot"].get("plans") or [{}]
    if all(plan.get("ref") == ref for plan in plans):
        return None
    return f"The control plane did not use {ref}. It is too old for --ref: upgrade it."


def start_and_wait(api: Api, args: argparse.Namespace) -> int:
    name = args.test
    run_id = starting = ""
    key = args.idempotency_key or str(uuid.uuid4())
    try:
        try:
            test = api.find_test(args.test)
            name = test["name"]
        except (ApiError, ConfigurationError) as exc:
            why = refusal(exc) if isinstance(exc, ApiError) else str(exc)
            return report(name, Outcome(Exit.COULD_NOT_RUN, why), None, args.junit)
        except Unreachable as exc:
            return report(name, Outcome(Exit.COULD_NOT_RUN, str(exc)), None, args.junit)

        warn_if_expiring(api)
        try:
            starting = test["id"]
            run = api.start(starting, key, args.ref, check=args.check)
        except ApiError as exc:
            return report(name, Outcome(Exit.COULD_NOT_RUN, refusal(exc)), None, args.junit)
        except Unreachable as exc:
            # The request may have arrived and only its answer been lost.
            why = f"{exc} A run may have started: check the list of runs."
            return report(name, Outcome(Exit.INCONCLUSIVE, why), None, args.junit)

        run_id = run["id"]
        say(f"Started run #{run['runNumber']} of {name}: {run_id}")
        if args.ref and (problem := ran_something_else(run, args.ref)):
            why = f"{problem} {abandon(api, run_id)}"
            return report(name, Outcome(Exit.COULD_NOT_RUN, why), None, args.junit)
        for plan in run["configurationSnapshot"].get("plans") or []:
            say(f"  {plan['planPath']} at commit {plan['commitSha']}")
            # A control plane from before this has no advice.
            for item in plan.get("advice", []):
                say(f"  advice: {item['message']}")
        if not args.wait:
            return int(Exit.PASSED)

        try:
            finished = follow(api, run_id, timeout=args.timeout)
        except (ApiError, Unreachable) as exc:
            # It may have run, so this is not "could not run".
            why = f"Lost sight of the run. {exc} {abandon(api, run_id)}"
            return report(name, Outcome(Exit.INCONCLUSIVE, why), None, args.junit)
        if finished is None:
            why = f"Gave up waiting. {abandon(api, run_id)}"
            return report(name, Outcome(Exit.INCONCLUSIVE, why), None, args.junit)
        if args.check:
            say_what_failed(api, run_id)
        return report(name, judge(finished), finished, args.junit)
    except Interrupted as stop:
        # A cancelled build must not leave its traffic behind.
        _ignore_signals()
        if run_id and args.wait:
            say(f"Interrupted. {abandon(api, run_id)}")
        elif starting and not run_id and args.wait:
            say(f"Interrupted. {abandon_start(api, starting, key, args.ref, check=args.check)}")
        elif not run_id:
            say("Interrupted. If a run had just started, it is in the list of runs.")
        return 128 + stop.signum


def wait_for(api: Api, args: argparse.Namespace) -> int:
    """Somebody else's run: watch it, and leave it alone."""
    run_id = str(args.run)
    try:
        warn_if_expiring(api)
        try:
            finished = follow(api, run_id, timeout=args.timeout)
        except ApiError as exc:
            return report(run_id, Outcome(Exit.COULD_NOT_RUN, refusal(exc)), None, args.junit)
        except Unreachable as exc:
            return report(run_id, Outcome(Exit.INCONCLUSIVE, str(exc)), None, args.junit)
        if finished is None:
            why = "Gave up waiting. The run was left as it is."
            return report(run_id, Outcome(Exit.INCONCLUSIVE, why), None, args.junit)
        return report(run_id, judge(finished), finished, args.junit)
    except Interrupted as stop:
        say("Interrupted. The run was left as it is.")
        return 128 + stop.signum


def _interrupt(signum: int, _: FrameType | None) -> NoReturn:
    raise Interrupted(signum)


def _ignore_signals() -> None:
    """While cancelling. CI systems send a second signal seconds after the
    first, and it must not land in the middle of stopping the load."""
    for caught in (signal.SIGINT, signal.SIGTERM):
        signal.signal(caught, signal.SIG_IGN)


def main(argv: list[str] | None = None) -> int:
    root = parser()
    args = root.parse_args(argv)
    key = os.environ.get("PLIMSOLL_API_KEY", "").strip()
    if not args.url:
        root.error("say where Plimsoll is, with --url or PLIMSOLL_URL")
    if not key:
        root.error("PLIMSOLL_API_KEY is not set")
    if not key.isascii() or not key.isprintable():
        root.error("PLIMSOLL_API_KEY is not a key")
    if args.area == "test" and not args.wait and (args.junit or args.timeout):
        root.error("--junit and --timeout need --wait")
    try:
        url = checked_url(args.url, insecure=args.insecure_http)
        if args.junit:
            # Before the load, not after it.
            args.junit.parent.mkdir(parents=True, exist_ok=True)
            # A report left by an earlier build must not pass for this one's.
            args.junit.unlink(missing_ok=True)
    except (ConfigurationError, OSError) as exc:
        root.error(str(exc))

    for caught in (signal.SIGINT, signal.SIGTERM):
        signal.signal(caught, _interrupt)
    api = Api(url, key)
    return start_and_wait(api, args) if args.area == "test" else wait_for(api, args)


if __name__ == "__main__":
    sys.exit(main())
