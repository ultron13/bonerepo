"""The plans that people are told to copy, and the page that tells them."""

import re
from pathlib import Path

import pytest

from plimsoll_contracts.jmx import parse_plan_file

ROOT = Path(__file__).resolve().parents[4]
EXAMPLES = ROOT / "examples" / "plans"
PLANS = sorted(EXAMPLES.rglob("*.jmx"))
GUIDE = (ROOT / "docs" / "writing-plans.md").read_text()


@pytest.mark.parametrize("plan", PLANS, ids=lambda plan: plan.name)
def test_there_is_nothing_to_say_about_a_plan_to_copy(plan: Path) -> None:
    summary = parse_plan_file(plan, EXAMPLES)
    assert [item.message for item in summary.advice] == []
    assert summary.workload_problems == []
    assert (summary.risky, summary.refused) == ([], [])
    assert summary.variables == ["API_HOST"]


@pytest.mark.parametrize("plan", PLANS, ids=lambda plan: plan.name)
def test_a_group_of_requests_does_not_count_the_pauses(plan: Path) -> None:
    """JMeter counts them unless it is told not to."""
    text = plan.read_text()
    told = '<boolProp name="TransactionController.includeTimers">false</boolProp>'
    assert text.count("<TransactionController ") == text.count(told)


def test_the_guide_has_every_plan_and_names_what_is_in_them() -> None:
    linked = set(re.findall(r"\(\.\./(examples/plans/[^)]+\.jmx)\)", GUIDE))
    assert linked == {str(plan.relative_to(ROOT)) for plan in PLANS}
    texts = "".join(plan.read_text() for plan in PLANS)
    for said in (
        "${__P(threads,1)}",
        "${__P(rampup,1)}",
        "${__P(duration,60)}",
        "${__P(API_HOST,)}",
        "${__P(schedule)}",
        "$.token",
        "NO_TOKEN",
        "Buy something",
    ):
        assert said in GUIDE and said in texts, said
