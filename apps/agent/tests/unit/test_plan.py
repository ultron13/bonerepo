"""The one element the agent adds to a plan."""

from pathlib import Path

from plimsoll_agent.plan import prepare
from plimsoll_contracts.jmx import parse_plan

PLAN = """<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2"><hashTree><TestPlan testclass="TestPlan"/><hashTree>
<ThreadGroup testclass="ThreadGroup" testname="Users">
<stringProp name="ThreadGroup.num_threads">${__P(threads,1)}</stringProp></ThreadGroup>
<hashTree><HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="R">
<stringProp name="HTTPSampler.domain">${API_HOST}</stringProp></HTTPSamplerProxy><hashTree/>
</hashTree></hashTree></hashTree></jmeterTestPlan>"""


def test_a_plan_that_needs_nothing_runs_as_it_is(tmp_path: Path) -> None:
    plan = tmp_path / "plan.jmx"
    plan.write_text(PLAN)
    assert prepare(plan, []) == plan


def test_the_copy_defines_what_the_plan_expects(tmp_path: Path) -> None:
    plan = tmp_path / "plan.jmx"
    plan.write_text(PLAN)
    assert parse_plan(PLAN).undefined == ["API_HOST"]

    derived = prepare(plan, ["API_HOST"])

    # Beside the original, because the paths inside it are relative.
    assert derived.parent == plan.parent
    assert plan.read_text() == PLAN
    after = parse_plan(derived.read_text())
    assert after.undefined == []
    assert after.defined == {"API_HOST": "${__P(API_HOST,)}"}
    assert [target.host for target in after.targets] == ["${API_HOST}"]
