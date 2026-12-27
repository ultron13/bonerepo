"""What a plan is advised about, and what is left in peace."""

import pytest
from jmeter_plans import http, plan, user_defined

from plimsoll_contracts.jmx import parse_plan

TIMER = '<ConstantTimer testclass="ConstantTimer" testname="Think"{more}/><hashTree/>'
PAUSE = TIMER.format(more="")
ASSERTION = '<ResponseAssertion testclass="ResponseAssertion" testname="Right"/><hashTree/>'
DEFAULTS = (
    '<ConfigTestElement testclass="ConfigTestElement" testname="Defaults">'
    '<stringProp name="HTTPSampler.response_timeout">30000</stringProp>'
    "</ConfigTestElement><hashTree/>"
)
GOOD = PAUSE + ASSERTION + DEFAULTS
CSV = (
    '<CSVDataSet testclass="CSVDataSet" testname="Pages">'
    '<stringProp name="filename">p.csv</stringProp>'
    '<stringProp name="variableNames">page</stringProp></CSVDataSet><hashTree/>'
)


def _codes(samplers: str, body: str = "") -> list[str]:
    return [item.code for item in parse_plan(plan(samplers, body)).advice]


def _named(name: str, path: str = "/") -> str:
    return http(path=path).replace('testname="Request"', f'testname="{name}"')


def _listener(name: str = "Tree", *, filename: str = "a.xml", **kept: str) -> str:
    kept = {"responseData": "true", "errors": "false"} | kept
    return (
        f'<ResultCollector guiclass="ViewResultsFullVisualizer" testclass="ResultCollector" '
        f'testname="{name}"><boolProp name="ResultCollector.error_logging">{kept["errors"]}'
        "</boolProp><objProp><name>saveConfig</name><value><responseData>"
        f"{kept['responseData']}</responseData></value></objProp>"
        f'<stringProp name="filename">{filename}</stringProp></ResultCollector><hashTree/>'
    )


def _loops(loops: str, forever: str = "false") -> str:
    return plan(http() + GOOD).replace(
        "</ThreadGroup>",
        '<elementProp name="ThreadGroup.main_controller" elementType="LoopController">'
        f'<boolProp name="LoopController.continue_forever">{forever}</boolProp>'
        f'<stringProp name="LoopController.loops">{loops}</stringProp></elementProp></ThreadGroup>',
    )


def test_a_plan_that_measures_well_is_left_in_peace() -> None:
    assert _codes(http() + GOOD) == []


def test_a_plan_with_every_common_mistake_is_told_each_once_and_by_name() -> None:
    advice = parse_plan(plan(_named("Home") + _named("Basket") + _listener())).advice
    assert {item.code: item.message.split(". ")[0] for item in advice} == {
        "ANSWERS_SAVED": '"Tree" writes every answer to a file',
        "NO_PAUSE": 'Users of "Users" never pause',
        "NO_ASSERTION": "Nothing looks at the answers",
        "NO_TIMEOUT": '"Basket", "Home" wait for an answer for ever',
    }


@pytest.mark.parametrize(
    ("listener", "expected"),
    [
        (_listener(), ["ANSWERS_SAVED"]),
        (_listener(responseData="false"), ["RESULTS_WRITTEN_TWICE"]),
        # Few, and worth having.
        (_listener(errors="true"), ["RESULTS_WRITTEN_TWICE"]),
        # Without a file it has nothing to do in a run without a screen.
        (_listener(filename=""), []),
        ('<ResultSaver testclass="ResultSaver" testname="Save"/><hashTree/>', ["ANSWERS_SAVED"]),
        (_listener().replace('testname="Tree"', 'testname="Tree" enabled="false"'), []),
    ],
)
def test_a_listener_matters_only_when_it_writes(listener: str, expected: list[str]) -> None:
    assert _codes(http() + GOOD + listener) == expected


@pytest.mark.parametrize(
    ("samplers", "body", "pauses"),
    [
        (PAUSE, "", True),
        ("", PAUSE, True),
        (TIMER.format(more=' enabled="false"'), "", False),
        # It gathers users to go at once.
        ('<SyncTimer testclass="SyncTimer" testname="All"/><hashTree/>', "", False),
        (
            '<TestAction testclass="TestAction" testname="Wait">'
            '<intProp name="ActionProcessor.action">1</intProp></TestAction><hashTree/>',
            "",
            True,
        ),
        # A pause while signing in is not one of the users'.
        (
            "",
            '<SetupThreadGroup testclass="SetupThreadGroup" testname="Before"/>'
            f"<hashTree>{PAUSE}</hashTree>",
            False,
        ),
    ],
)
def test_a_pause_counts_where_it_holds(samplers: str, body: str, pauses: bool) -> None:
    codes = _codes(http() + ASSERTION + DEFAULTS + samplers, body)
    assert codes == ([] if pauses else ["NO_PAUSE"])


def test_users_that_arrive_at_a_rate_need_no_pause() -> None:
    text = plan(http() + ASSERTION + DEFAULTS, threads="${__P(schedule)}")
    advice = parse_plan(text.replace("ThreadGroup", "OpenModelThreadGroup")).advice
    assert advice == []


@pytest.mark.parametrize(
    ("loops", "forever", "ends"),
    [("1", "false", True), ("-1", "false", False), ("1", "true", False), ("${N}", "false", False)],
)
def test_users_that_leave_early_are_pointed_out(loops: str, forever: str, ends: bool) -> None:
    codes = [item.code for item in parse_plan(_loops(loops, forever)).advice]
    assert codes == (["ENDS_EARLY"] if ends else [])


@pytest.mark.parametrize(
    ("name", "varies"),
    [
        ("Page ${page}", True),
        ("Order ${__UUID()}", True),
        # The same from the first request to the last.
        ("${SHOP} home", False),
        ("${__P(shop,eu)} home", False),
    ],
)
def test_a_name_that_changes_is_no_name(name: str, varies: bool) -> None:
    body = CSV + user_defined(SHOP="${__P(SHOP)}")
    assert _codes(_named(name) + GOOD, body) == (["NAME_VARIES"] if varies else [])


def _together(inside: str, told: str = "") -> str:
    return (
        '<TransactionController testclass="TransactionController" testname="Buy">'
        f"{told}</TransactionController><hashTree>{inside}</hashTree>"
    )


NOT_COUNTED = '<boolProp name="TransactionController.includeTimers">false</boolProp>'
WAIT = (
    '<TestAction testclass="TestAction" testname="Wait">'
    '<intProp name="ActionProcessor.action">1</intProp></TestAction><hashTree/>'
)


@pytest.mark.parametrize(
    ("samplers", "counted"),
    [
        # Whether the timer is inside, or around it.
        (_together(http() + PAUSE), True),
        (_together(http()) + PAUSE, True),
        (PAUSE + "<LoopController/><hashTree>" + _together(http()) + "</hashTree>", True),
        (_together(http().replace("<hashTree/>", f"<hashTree>{PAUSE}</hashTree>")), True),
        (_together(http() + WAIT) + PAUSE, True),
        # Ticked, and not only left out.
        (_together(http() + PAUSE, NOT_COUNTED.replace("false", "true")), True),
        (_together(http() + PAUSE, NOT_COUNTED), False),
        # The pause is between the visits, or belongs to another request.
        (_together(http()) + WAIT, False),
        (_together(http()) + http().replace("<hashTree/>", f"<hashTree>{PAUSE}</hashTree>"), False),
        (_together(http()) + _together(PAUSE + http(), NOT_COUNTED), False),
        # Turned off, or with nothing to wait before.
        (_together(http() + TIMER.format(more=' enabled="false"')) + WAIT, False),
        (_together("") + PAUSE, False),
    ],
)
def test_a_transaction_that_takes_a_pause_for_an_answer(samplers: str, counted: bool) -> None:
    advice = parse_plan(plan(samplers + ASSERTION + DEFAULTS)).advice
    assert [item.code for item in advice] == (["PAUSE_COUNTED"] if counted else [])
    assert all(item.message.startswith('"Buy" counts') for item in advice)


def test_two_requests_under_one_name_are_pointed_out() -> None:
    same = _named("Page", "/a") + _named("Page", "/a")
    assert _codes(same + GOOD) == []
    assert _codes(same + _named("Page", "/b") + GOOD) == ["NAME_SHARED"]


def test_a_timeout_may_be_the_request_s_own_or_a_limit_on_everything() -> None:
    # "0" is how somebody writes none.
    assert _codes(http() + PAUSE + ASSERTION + DEFAULTS.replace("30000", "0")) == ["NO_TIMEOUT"]
    limit = '<SampleTimeout testclass="SampleTimeout" testname="Limit"/><hashTree/>'
    assert _codes(http() + PAUSE + ASSERTION + limit) == []


def test_advice_stays_short_whatever_the_plan_is() -> None:
    """It is kept with every run."""
    many = "".join(_named(f"{number}{'x' * 5000}") for number in range(500))
    advice = parse_plan(plan(many)).advice
    assert all(len(item.message) < 700 for item in advice)
    assert "and 497 more" in advice[-1].message
