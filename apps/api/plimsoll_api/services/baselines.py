"""Which run a test is held against, and what holding it says.

The arithmetic is in `comparison`. This is what surrounds it: which runs can be
held against each other, what to say about those that are not quite alike, and what
a pipeline is told.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import baselines as repo
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit, performance_tests, results
from plimsoll_api.services import runs as runs_service
from plimsoll_api.services.comparison import Compared, Side, Stretch, compare
from plimsoll_contracts.comparison import (
    DEFAULT_TOLERANCE_PERCENT,
    Baseline,
    BaselineInput,
    Change,
    ComparedMetric,
    RunComparison,
)
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.results import RunMetricsResponse
from plimsoll_contracts.runs import RunStatus

# Enough for a line in a build log.
SHOWN_REASONS = 3
# As a run keeps them.
LOAD = ("virtualUsers", "durationSeconds", "rampUpSeconds")


async def current(session: AsyncSession, test_id: uuid.UUID) -> Baseline | None:
    row = await repo.get(session, test_id)
    if row is None:
        return None
    return Baseline(
        run_id=row.run_id,
        run_number=row.run_number,
        tolerance_percent=row.tolerance_percent,
        gate=row.gate,
        created_at=row.created_at,
    )


async def choose(
    session: AsyncSession, principal: AccessClaims, test_id: uuid.UUID, body: BaselineInput
) -> Baseline:
    await performance_tests.require(session, test_id)
    run = await runs_service.require(session, body.run_id)
    if run.performance_test_id != test_id:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, "That run is of another test.")
    summary = run.summary or {}
    # What everything after it is measured against has to have been measured itself.
    problem = None
    if run.configuration_snapshot.get("check"):
        problem = "That run was a check: one user, once."
    elif run.status != RunStatus.COMPLETED:
        problem = "That run did not complete."
    elif run.degraded:
        problem = (
            "That run is degraded: it sent less than was asked, part of it is "
            "missing, or its generators were short of processor."
        )
    elif summary.get("stoppedEarly"):
        problem = "That run was stopped because its target was failing."
    elif summary.get("unanswered"):
        problem = "In that run, users were never answered, and that is not in its results."
    elif not (summary.get(results.KEPT_RESULTS) or {}).get("totalSamples"):
        problem = "That run kept no results."
    if problem:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, problem)

    before = await current(session, test_id)
    await repo.put(
        session,
        org_id=principal.organization_id,
        run=run,
        tolerance_percent=body.tolerance_percent,
        gate=body.gate,
        created_by=principal.user_id,
    )
    after = await current(session, test_id)
    if after is None:  # pragma: no cover - written in this transaction
        raise PlimsollError(ErrorCode.INTERNAL, "The baseline was not saved.")
    # In full: a worse baseline makes a worse release pass.
    await audit.record(
        session,
        principal=principal,
        action="baseline.chosen",
        entity_type="performance_test",
        entity_id=test_id,
        metadata={
            "before": before.model_dump(mode="json") if before else None,
            "after": after.model_dump(mode="json"),
        },
    )
    return after


async def forget(session: AsyncSession, principal: AccessClaims, test_id: uuid.UUID) -> None:
    await performance_tests.require(session, test_id)
    before = await current(session, test_id)
    if before is not None and await repo.remove(session, test_id):
        await audit.record(
            session,
            principal=principal,
            action="baseline.removed",
            entity_type="performance_test",
            entity_id=test_id,
            metadata={"before": before.model_dump(mode="json")},
        )


def side_of(run: Any) -> Side | None:
    """A finished run, from what it kept."""
    summary = run.summary or {}
    kept = summary.get(results.KEPT_RESULTS)
    if not kept:
        return None

    def stretches(key: str) -> dict[str, list[Stretch]]:
        return {
            name: [Stretch(*item) for item in items]
            for name, items in (summary.get(key) or {}).items()
        }

    return Side(
        results=RunMetricsResponse.model_validate(kept),
        stretches=stretches(results.KEPT_STRETCHES),
        steady=stretches(results.KEPT_STEADY_STRETCHES),
    )


def same_load(one: Any, other: Any) -> bool:
    # Runs from before there were rates do not say that they had none.
    rates = [run.configuration_snapshot["workload"].get("arrivals") for run in (one, other)]
    # Asked for and not looked for: a name that is not there would be equal to itself.
    return rates[0] == rates[1] and all(
        one.configuration_snapshot["workload"][name]
        == other.configuration_snapshot["workload"][name]
        for name in LOAD
    )


def _differences(before: Any, after: Any, sides: tuple[Side, Side], steady: bool) -> list[str]:
    old, new = before.configuration_snapshot, after.configuration_snapshot
    said = []
    if before.performance_test_id != after.performance_test_id:
        said.append("These are runs of two different tests.")
    if not same_load(before, after):
        said.append(
            "They did not send the same load, so a difference may be the load's and "
            "throughput is not judged."
        )
    if [plan["planPath"] for plan in old["plans"]] != [plan["planPath"] for plan in new["plans"]]:
        said.append("They ran different plans.")
    if len(old["generators"]) != len(new["generators"]) or old.get("pool") != new.get("pool"):
        said.append("Their generators were not the same, in number, image or size.")
    said.extend(f"Run {run.run_number} is degraded." for run in (before, after) if run.degraded)
    if not all(side.stretches for side in sides):
        said.append(
            "One of them is from before runs kept how they went along the way, so the "
            "tolerance decides alone."
        )
    if not steady and any(side.results.steady for side in sides):
        said.append(
            "One of them has no figures, or too few, for the time in which all users were "
            "there. Both are compared from their beginning."
        )
    return said


def between(
    before: Any, old: Side, after: Any, new: Side, tolerance_percent: int
) -> tuple[RunComparison, Compared]:
    found = compare(
        old, new, tolerance_percent=tolerance_percent, same_load=same_load(before, after)
    )
    return (
        RunComparison(
            run_id=after.id,
            run_number=after.run_number,
            baseline_run_id=before.id,
            baseline_run_number=before.run_number,
            tolerance_percent=tolerance_percent,
            steady=found.steady,
            verdict=found.verdict,
            overall=found.overall,
            transactions=found.transactions,
            missing=found.missing,
            added=found.added,
            reasons=[sentence(name, metric) for name, metric in found.reasons]
            + [f"{name} was not measured this time." for name in found.missing],
            warnings=_differences(before, after, (old, new), found.steady),
        ),
        found,
    )


async def with_run(
    session: AsyncSession, run_id: uuid.UUID, baseline_run_id: uuid.UUID
) -> RunComparison:
    """Any two finished runs, asked for by somebody looking at them."""
    after = await runs_service.require(session, run_id)
    before = await runs_service.require(session, baseline_run_id)
    old, new = side_of(before), side_of(after)
    if old is None or new is None:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED, "Both runs have to have finished, with results."
        )
    chosen = await repo.get(session, after.performance_test_id)
    tolerance = chosen.tolerance_percent if chosen else DEFAULT_TOLERANCE_PERCENT
    return between(before, old, after, new, tolerance)[0]


NAMES = {"p95": "95th percentile", "error_rate": "errors", "throughput": "throughput"}


def sentence(name: str, metric: ComparedMetric) -> str:
    was, now = metric.baseline, metric.current
    if metric.metric == "error_rate":
        return f"{name}: errors {now:.2%}, was {was:.2%}."
    unit = " ms" if metric.metric == "p95" else "/s"
    change = f" ({metric.change:+.0%})" if metric.change is not None else ""
    return f"{name}: {NAMES[metric.metric]} {now:g}{unit}, was {was:g}{unit}{change}."


def as_rule(said: RunComparison | None, pinned: dict[str, Any], *, alike: bool) -> dict[str, Any]:
    """The comparison as a limit, which is what every version of the command and
    every report already knows how to show.

    A gate that cannot see does not open: SKIPPED is one that was not judged, and
    the run does not pass.
    """
    rule = {
        "name": f"No worse than run {pinned['runNumber']}",
        "metric": "baseline",
        "entity": None,
        "operator": "lte",
        "threshold": pinned["tolerancePercent"],
        "unit": "%",
        "actual": None,
        "verdict": "SKIPPED",
        "detail": "",
    }
    if said is None:
        return {**rule, "detail": "The results of that run are not there to compare with."}
    if not alike:
        return {
            **rule,
            "detail": "The test does not send the load it did then. Choose a new baseline.",
        }
    if said.verdict is Change.TOO_FEW:
        return {**rule, "detail": "Too few requests to compare."}
    if said.verdict is Change.WORSE:
        shown = said.reasons[:SHOWN_REASONS]
        if more := len(said.reasons) - len(shown):
            shown.append(f"And {more} more, on the run's page.")
        return {**rule, "verdict": "FAIL", "detail": " ".join(shown)}
    return {**rule, "verdict": "PASS"}
