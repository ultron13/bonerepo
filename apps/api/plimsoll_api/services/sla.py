"""SLA evaluation: rules in, verdict out.

Pure, which is what lets it be tested exhaustively without a run. It reads only
the merged summary -- a rule evaluated against one generator's view is a rule
evaluated against a fraction of the load, and would pass or fail for reasons
that have nothing to do with the system under test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from plimsoll_contracts.performance_tests import (
    SlaMetric,
    SlaOperator,
    SlaRuleSpec,
    SlaSeverity,
    unit_factor,
)
from plimsoll_contracts.results import RunMetricsResponse, TransactionSummary


class Verdict(IntEnum):
    """Ordered by severity, and an IntEnum because that ordering is used: the
    run takes the worst of its rules, and `max` is how it says so."""

    PASS = 0
    SKIPPED = 1
    WARNING = 2
    FAIL = 3
    # Not worse than a failure: no answer at all, whatever the rules say.
    INCONCLUSIVE = 4


@dataclass(frozen=True)
class RuleOutcome:
    name: str
    metric: str
    entity: str | None
    operator: str
    threshold: float
    actual: float | None
    verdict: Verdict
    detail: str
    # What the threshold was written in. `actual` stays in the measured unit --
    # milliseconds, a ratio, or requests a second -- for whoever computes with it.
    unit: str | None = None
    # Of the whole run although it has a steady part, in which there was too little of it.
    whole_run: bool = False


@dataclass(frozen=True)
class SlaResult:
    outcome: Verdict
    detail: str
    rules: list[RuleOutcome] = field(default_factory=list)


_COMPARISONS = {
    SlaOperator.LT: lambda actual, threshold: actual < threshold,
    SlaOperator.LTE: lambda actual, threshold: actual <= threshold,
    SlaOperator.GT: lambda actual, threshold: actual > threshold,
    SlaOperator.GTE: lambda actual, threshold: actual >= threshold,
}


def _from_transaction(metric: SlaMetric, item: TransactionSummary) -> float | None:
    return {
        SlaMetric.P50: float(item.p50),
        SlaMetric.P90: float(item.p90),
        SlaMetric.P95: float(item.p95),
        SlaMetric.P99: float(item.p99),
        SlaMetric.AVG: item.mean,
        SlaMetric.ERROR_RATE: item.error_rate,
        SlaMetric.THROUGHPUT: item.throughput,
    }.get(metric)


def _actual(rule: SlaRuleSpec, summary: RunMetricsResponse) -> tuple[float | None, str]:
    if rule.entity is None:
        # The whole run, from every request's merged distribution -- never from
        # each transaction's own figure, which would let a rare one outvote a
        # common one.
        if summary.overall is None:
            return None, "The run recorded no samples."
        return _from_transaction(rule.metric, summary.overall), ""

    match = next((item for item in summary.transactions if item.transaction == rule.entity), None)
    if match is None:
        return None, f"The transaction {rule.entity!r} produced no data in this run."
    value = _from_transaction(rule.metric, match)
    if value is None:
        return None, f"No data for {rule.metric} on {rule.entity!r}."
    return value, ""


def _broken(rule: SlaRuleSpec) -> Verdict:
    return Verdict.WARNING if rule.severity is SlaSeverity.WARNING else Verdict.FAIL


WORDS = {
    SlaOperator.LT: "under",
    SlaOperator.LTE: "at most",
    SlaOperator.GT: "over",
    SlaOperator.GTE: "at least",
}


def _explain(rule: SlaRuleSpec, actual: float, factor: float) -> str:
    """In the unit the rule was written in: "1.1%, and must be under 1%"."""
    unit = (rule.unit or "").strip()
    return (
        f"{actual / factor:.4g}{unit}, and must be {WORDS[rule.operator]} {rule.threshold:g}{unit}"
    )


def evaluate(
    rules: list[SlaRuleSpec],
    summary: RunMetricsResponse,
    *,
    degraded: bool,
    missing_samples: int = 0,
    doubts: str = "",
    less_load: str = "",
) -> SlaResult:
    outcomes: list[RuleOutcome] = []
    # The load that was asked for, and not the climb to it.
    judged = summary.judged()
    part = summary.steady if summary.steady and summary.steady.judged else None
    steady = {item.transaction for item in part.transactions} if part else None
    unmeasured = Verdict.PASS
    for rule in rules:
        if not rule.enabled:
            continue

        actual, reason = _actual(rule, judged)
        factor = unit_factor(rule.metric, rule.unit)
        threshold = rule.threshold * (factor or 1.0)
        if factor is None:
            actual, reason = None, f"{rule.unit!r} is not a unit of {rule.metric}."
        if actual is None:
            # Absent is not satisfied. A gate that opens when it cannot see is
            # not a gate, so a rule nothing was measured against counts as
            # broken, at its own severity. SKIPPED is kept on the rule itself
            # to say why.
            unmeasured = max(unmeasured, _broken(rule))
            outcomes.append(
                RuleOutcome(
                    name=rule.name,
                    metric=str(rule.metric),
                    entity=rule.entity,
                    operator=str(rule.operator),
                    threshold=rule.threshold,
                    actual=None,
                    verdict=Verdict.SKIPPED,
                    detail=reason,
                    unit=rule.unit,
                )
            )
            continue

        held = _COMPARISONS[rule.operator](actual, threshold)
        verdict = Verdict.PASS if held else _broken(rule)
        outcomes.append(
            RuleOutcome(
                name=rule.name,
                metric=str(rule.metric),
                entity=rule.entity,
                operator=str(rule.operator),
                threshold=rule.threshold,
                actual=actual,
                verdict=verdict,
                detail="" if held else _explain(rule, actual, factor or 1.0),
                unit=rule.unit,
                whole_run=steady is not None
                and rule.entity is not None
                and rule.entity not in steady,
            )
        )

    found = [item.verdict for item in outcomes if item.verdict is not Verdict.SKIPPED]
    outcome = max([unmeasured, *found])
    detail = ""

    if not summary.total_samples:
        # Whatever the rules say, a run that sent nothing proved nothing.
        return SlaResult(
            outcome=Verdict.FAIL, detail="The run recorded no samples.", rules=outcomes
        )

    if degraded:
        # The run generated less load than planned, so its numbers describe a
        # test that was never actually run. It cannot be a clean pass.
        detail = "The run lost capacity and its results are degraded."
        outcome = max(outcome, Verdict.WARNING)

    if missing_samples:
        # The slow ones may be exactly the ones that never arrived.
        measured = summary.total_samples + missing_samples
        detail = " ".join(
            filter(
                None,
                [
                    detail,
                    f"{missing_samples:,} of {measured:,} measurements never arrived, "
                    "so these results are incomplete.",
                ],
            )
        )
        outcome = max(outcome, Verdict.WARNING)

    if summary.steady and part is None and outcomes:
        few = summary.steady.overall.count
        detail = " ".join(
            filter(
                None,
                [
                    detail,
                    f"{few:,} of {summary.total_samples:,} requests came after the last user had "
                    "started, which is too few to judge by. The limits were held against the "
                    "whole run. Give it more time after the ramp-up.",
                ],
            )
        )

    if less_load:
        # What broke a limit under less than was asked would have broken it under all of it.
        # What kept to it says nothing.
        detail = " ".join(filter(None, [less_load, detail]))
        if outcome is not Verdict.FAIL:
            outcome = Verdict.INCONCLUSIVE

    if doubts:
        # Broken or kept, a limit was held against the generator as much as against the
        # target. The rules keep what they found, for whoever looks into it.
        detail = " ".join(filter(None, [doubts, detail]))
        outcome = Verdict.INCONCLUSIVE

    return SlaResult(outcome=outcome, detail=detail, rules=outcomes)
