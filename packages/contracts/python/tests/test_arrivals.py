"""Load asked for as a rate, and what a plan has to be to send it."""

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from plimsoll_contracts import arrivals
from plimsoll_contracts.arrivals import ArrivalStage
from plimsoll_contracts.jmx import parse_plan
from plimsoll_contracts.performance_tests import WorkloadSpec


def _stage(seconds: int, rate: float, ramped: bool = False) -> dict[str, Any]:
    return {"seconds": seconds, "perSecond": rate, "ramped": ramped}


def _workload(stages: list[dict[str, Any]] | None, seconds: int, **more: Any) -> WorkloadSpec:
    return WorkloadSpec.model_validate(
        {
            "virtualUsers": 500,
            "durationSeconds": seconds,
            "generatorPoolId": str(uuid.uuid4()),
            "arrivals": stages,
            **more,
        }
    )


def test_a_climb_to_a_rate_that_stays_is_the_ramp() -> None:
    climbed = _workload([_stage(30, 50, True), _stage(60, 50)], 90)
    assert climbed.ramp_up_seconds == 30
    assert climbed.model_dump(mode="json")["arrivals"][0] == _stage(30, 50, True)


@pytest.mark.parametrize(
    "stages",
    [
        [_stage(90, 50)],
        # Never at a rate that stays.
        [_stage(90, 50, True)],
        [_stage(30, 10, True), _stage(30, 50), _stage(30, 10)],
        [_stage(30, 10), _stage(30, 20), _stage(30, 30)],
    ],
)
def test_steps_and_spikes_have_no_steady_part(stages: list[dict[str, Any]]) -> None:
    assert _workload(stages, 90, rampUpSeconds=20).ramp_up_seconds == 0


@pytest.mark.parametrize(
    ("stages", "seconds", "why"),
    [
        ([_stage(30, 50)], 60, "the stages take 30 seconds"),
        ([_stage(30, 0)], 30, "a rate above nought"),
        ([], 30, "at least 1 item"),
        ([_stage(30, -1)], 30, "greater than or equal to 0"),
        ([_stage(30, 10_001)], 30, "less than or equal to 10000"),
        ([_stage(30, float("inf"))], 30, "finite"),
        ([_stage(1, 1)] * 51, 51, "at most 50 items"),
    ],
)
def test_what_is_not_a_load_is_refused(
    stages: list[dict[str, Any]], seconds: int, why: str
) -> None:
    with pytest.raises(ValidationError, match=why):
        _workload(stages, seconds)


def test_generators_send_a_part_each_and_all_of_it_together() -> None:
    whole = [ArrivalStage.model_validate(_stage(30, 50))]
    parts = [arrivals.part(whole, users / 7)[0].per_second for users in (3, 2, 2)]
    assert sum(parts) == pytest.approx(50)
    assert parts[0] == pytest.approx(50 * 3 / 7)
    assert whole[0].per_second == 50


def test_it_is_said_in_words() -> None:
    def said(*stages: dict[str, Any]) -> str:
        return arrivals.described([ArrivalStage.model_validate(stage) for stage in stages])

    assert said(_stage(5, 50, True), _stage(30, 50)) == "50 a second"
    assert said(_stage(5, 10), _stage(5, 200), _stage(5, 0.5)) == "0.5 to 200 a second in 3 stages"


GROUP = """<jmeterTestPlan><hashTree><TestPlan testname="P"/><hashTree>
<{kind} testname="Visitors"><stringProp name="x">{value}</stringProp></{kind}><hashTree/>
</hashTree></hashTree></jmeterTestPlan>"""


@pytest.mark.parametrize(
    ("kind", "value", "takes", "wired"),
    [
        ("OpenModelThreadGroup", "${__P(schedule)}", True, True),
        # As JMeter saves it.
        (
            "org.apache.jmeter.threads.openmodel.OpenModelThreadGroup",
            "${__P(schedule)}",
            True,
            True,
        ),
        # As it could be written before there were rates.
        ("OpenModelThreadGroup", "rate(${__P(threads)}/sec)", False, True),
        ("OpenModelThreadGroup", "rate(5/sec)", False, False),
        # Which knows no schedule, whatever it reads.
        ("ThreadGroup", "${__P(schedule)}", False, False),
        ("ThreadGroup", "${__P(threads)}", False, True),
    ],
)
def test_which_plans_take_a_rate(kind: str, value: str, takes: bool, wired: bool) -> None:
    summary = parse_plan(GROUP.format(kind=kind, value=value))
    assert summary.takes_schedule is takes
    assert (not summary.workload_problems) is wired
    assert "schedule" not in summary.variables
