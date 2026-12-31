"""What a finished run means to a pipeline. Pure, so every case has a test."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum
from typing import Any


class Exit(IntEnum):
    """Pipelines depend on these numbers. Add to them; never change one."""

    PASSED = 0
    BROKE_A_LIMIT = 1
    # argparse's own.
    USAGE = 2
    COULD_NOT_RUN = 3
    INCONCLUSIVE = 4


@dataclass(frozen=True)
class Rule:
    name: str
    verdict: str
    detail: str


@dataclass(frozen=True)
class Outcome:
    code: Exit
    # One sentence, for a person who has only the build log.
    reason: str
    rules: list[Rule] = field(default_factory=list)


def judge(run: dict[str, Any]) -> Outcome:
    """The server decides whether limits were kept. This decides which kind of
    bad news it is, because they go to different people: a limit that was broken
    is about the release, and a run that proved nothing is about the test."""
    summary = run.get("summary") or {}
    status = run["status"]
    if status == "FAILED":
        why = summary.get("reason") or summary.get("error") or "No reason was recorded."
        return Outcome(Exit.COULD_NOT_RUN, f"The run failed: {why}")
    if status == "CANCELLED":
        return Outcome(Exit.INCONCLUSIVE, "The run was cancelled, so it has no result.")

    sla = summary.get("sla") or {}
    rules = [
        Rule(name=item["name"], verdict=item["verdict"], detail=item.get("detail") or "")
        for item in sla.get("rules") or []
    ]
    said = sla.get("detail") or ""
    result = run.get("slaResult")

    if result == "INCONCLUSIVE":
        # Before the limits: one that looks broken may be the generator's doing.
        unjudged = [
            replace(rule, verdict="SKIPPED", detail=f"Not judged. {rule.detail}")
            if rule.verdict == "FAIL"
            else rule
            for rule in rules
        ]
        return Outcome(Exit.INCONCLUSIVE, said or "The run proved nothing.", unjudged)

    broken = [rule for rule in rules if rule.verdict == "FAIL"]
    if broken:
        note = f" {said}" if said else ""
        return Outcome(
            Exit.BROKE_A_LIMIT, f"{len(broken)} of {len(rules)} limits broken.{note}", rules
        )
    if result == "FAIL":
        # No limit was measured and found broken, so this is not slowness: the
        # server fails what it could not see.
        unseen = [rule.name for rule in rules if rule.verdict == "SKIPPED"]
        return Outcome(
            Exit.INCONCLUSIVE,
            said or f"Nothing was measured for: {', '.join(unseen) or 'this run'}.",
            rules,
        )
    if run.get("degraded"):
        return Outcome(
            Exit.INCONCLUSIVE, said or "The run lost capacity and its results are degraded.", rules
        )
    if result not in {"PASS", "WARNING"}:
        # Including a verdict this version has never heard of.
        return Outcome(Exit.INCONCLUSIVE, f"The run ended with the verdict {result}.", rules)
    if not rules:
        return Outcome(Exit.PASSED, "The run completed. It has no limits, so nothing could fail.")
    if result == "WARNING":
        return Outcome(Exit.PASSED, "Passed, with warnings.", rules)
    note = f" {said}" if said else ""
    return Outcome(Exit.PASSED, f"All {len(rules)} limits kept.{note}", rules)
