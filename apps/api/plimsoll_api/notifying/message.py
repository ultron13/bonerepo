"""What people are told when a run ends. Words only: no secret is ever in a summary,
and nothing else of the run goes in here."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

LIMITS_SHOWN = 5


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    # Whether somebody who only wants to hear of problems hears of this.
    problem: bool


def _flat(text: str) -> str:
    """One line. A name with a line break in it would write a message of its own."""
    return " ".join(text.split())


def ended(run: Any) -> tuple[str, bool, list[str]]:
    """How, whether that is a problem, and what there is to say about it."""
    summary = run.summary or {}
    sla = summary.get("sla") or {}
    broken = [rule for rule in sla.get("rules") or [] if rule.get("verdict") == "FAIL"]
    lines: list[str] = []

    if run.status == "FAILED":
        what, problem = "could not run", True
        lines.append(summary.get("reason") or summary.get("error") or "No reason was recorded.")
    elif run.sla_result == "INCONCLUSIVE":
        what, problem = "proved nothing", True
        lines.append(sla.get("detail") or "")
    elif broken:
        what, problem = "broke a limit" if len(broken) == 1 else f"broke {len(broken)} limits", True
        for rule in broken[:LIMITS_SHOWN]:
            detail = f": {rule['detail']}" if rule.get("detail") else ""
            lines.append(f"- {rule['name']}{detail}")
        if more := len(broken) - LIMITS_SHOWN:
            lines += [f"- and {more} more"] if more > 0 else []
        if sla.get("detail"):
            lines.append(sla["detail"])
    elif run.degraded or run.sla_result == "FAIL":
        what, problem = "proved nothing", True
        lines.append(sla.get("detail") or "A limit had nothing to measure.")
    elif run.sla_result == "WARNING":
        what, problem = "passed, with a warning", True
        lines.append(sla.get("detail") or "")
    else:
        what, problem = "passed", False
        results = summary.get("results") or {}
        steady = results.get("steady") or {}
        overall = (steady if steady.get("judged", True) and steady else results).get(
            "overall"
        ) or {}
        if overall:
            lines.append(
                f"95th percentile {overall['p95']} ms, {overall['errorRate']:.2%} errors, "
                f"{overall['throughput']:.1f} requests a second."
            )

    return what, problem, [_flat(line) for line in lines if line]


def not_started(*, test: str, project: str, when: str, reason: str, link: str) -> Message:
    return Message(
        title=f"{_flat(test)}, the run of {when}, did not start",
        body="\n".join([_flat(reason), "", f"{_flat(project)}: {link}"]),
        problem=True,
    )


def about(run: Any, *, test: str, project: str, link: str) -> Message:
    what, problem, lines = ended(run)
    return Message(
        title=f"{_flat(test)}, run {run.run_number}, {what}",
        body="\n".join([*lines, "", f"{_flat(project)}: {link}"]),
        problem=problem,
    )
