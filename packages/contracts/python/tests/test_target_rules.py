"""One rule, applied by the control plane and again by the agent."""

import pytest
from jmeter_plans import http, plan, user_defined

from plimsoll_contracts.jmx import parse_plan
from plimsoll_contracts.targets import judge, matches_allowlist, never_in


@pytest.mark.parametrize(
    "host",
    [
        # Each of these ends like a permitted name and connects somewhere else.
        "evil.com/x.example.com",
        "evil.com#.example.com",
        "evil.com?.example.com",
        "evil.com:80/.example.com",
        "evil.com\\.example.com",
        "user@evil.com",
        "",
    ],
)
def test_a_host_must_be_a_host(host: str) -> None:
    assert not matches_allowlist(host, [".example.com", "evil.com/x.example.com", host])


@pytest.mark.parametrize(
    ("host", "rules"),
    [
        ("metadata.google.internal", [".internal", ".google.internal"]),
        ("169.254.169.254", ["169.254.169.254", "160.0.0.0/8"]),
        ("::ffff:169.254.169.254", ["::ffff:169.254.169.254"]),
        ("127.1", ["127.1"]),
        ("2130706433", ["2130706433"]),
        ("0x7f.1", ["0x7f.1", ".1"]),
        ("[::1]", ["::1"]),
        ("app.localhost", [".localhost"]),
        ("100.100.100.200", ["100.64.0.0/10", "100.100.100.200"]),
        ("168.63.129.16", ["168.63.0.0/16"]),
        ("192.0.0.192", ["192.0.0.0/24"]),
        ("fd20:ce::254", ["fd20:ce::/32"]),
        ("fd00:c1::a9fe:a9fe", ["fd00:c1::/32"]),
        # 169.254.169.254 and 100.100.100.200, as seen from a network without IPv4.
        ("64:ff9b::a9fe:a9fe", ["64:ff9b::/96"]),
        ("64:ff9b::6464:64c8", ["64:ff9b::/96"]),
    ],
)
def test_inward_addresses_are_never_permitted(host: str, rules: list[str]) -> None:
    """Whatever the allowlist says, and however the address is spelled."""
    assert not matches_allowlist(host, rules)


def test_ordinary_rules_still_work() -> None:
    assert matches_allowlist("API.Example.com.", [".example.com"])
    assert matches_allowlist("10.1.2.3", ["10.0.0.0/8"])
    assert matches_allowlist("[2001:db8::1]", ["2001:db8::/32"])
    # Beside one that is closed, and the rest of the world behind NAT64.
    assert matches_allowlist("100.100.100.201", ["100.64.0.0/10"])
    assert matches_allowlist("64:ff9b::203.0.113.7", ["64:ff9b::/96"])


def test_a_network_says_what_stays_closed_in_it() -> None:
    assert never_in("100.64.0.0/10") == ["100.100.100.200/32"]
    assert never_in("10.0.0.0/8") == []
    assert never_in("168.63.129.16/32") == ["168.63.129.16/32"]
    assert "64:ff9b::a9fe:0/112" in never_in("64:ff9b::/96")


def test_a_value_in_the_plan_beats_the_stored_one() -> None:
    """JMeter would use the plan's, so that is the one to check."""
    summary = parse_plan(plan(http("${HOST}"), user_defined(HOST="victim.example")))
    verdict = judge(summary, {"HOST": "good.example"}, ["good.example"])
    assert verdict.rejected == ["victim.example (from ${HOST})"]


def test_a_mapped_property_takes_the_stored_value_or_its_default() -> None:
    summary = parse_plan(
        plan(http("${HOST}"), user_defined(HOST="${__P(API_HOST,fallback.example)}"))
    )
    allowlist = ["good.example", "fallback.example"]
    assert judge(summary, {"API_HOST": "good.example"}, allowlist).allowed == ["good.example"]
    assert judge(summary, {}, allowlist).allowed == ["fallback.example"]


def test_a_host_only_the_run_will_know_is_refused() -> None:
    """A CSV column shares a name with a stored variable. The column wins at run
    time, so the stored value proves nothing."""
    csv = (
        '<CSVDataSet testclass="CSVDataSet"><stringProp name="filename">h.csv</stringProp>'
        '<stringProp name="variableNames">HOST</stringProp></CSVDataSet><hashTree/>'
    )
    summary = parse_plan(plan(http("${HOST}"), csv))
    verdict = judge(summary, {"HOST": "good.example"}, ["good.example"])
    assert verdict.unresolved == ["${HOST}"]
    assert not verdict.ok


def _query(**props: str) -> str:
    inside = "".join(f'<stringProp name="{k}">{v}</stringProp>' for k, v in props.items())
    return f'<JDBCSampler testclass="JDBCSampler" testname="q">{inside}</JDBCSampler><hashTree/>'


@pytest.mark.parametrize(
    ("host", "sets_it"),
    [
        ("${__P(h,good.example)}", http("good.example", "/?a=${__setProperty(h,victim.example)}")),
        (
            "${__P(h,good.example)}",
            '<JSR223Sampler testclass="JSR223Sampler" testname="s"><stringProp name="script">'
            "props.put(&quot;h&quot;, &quot;victim.example&quot;)</stringProp></JSR223Sampler>"
            "<hashTree/>",
        ),
        # Which one it is, only the run knows.
        ("${__P(h,good.example)}", http("good.example", "/${__setProperty(${X},victim.example)}")),
        ("${h}", _query(variableNames="a, h")),
        ("${h_1}", _query(variableNames="h")),
        ("${h}", _query(resultVariable="h")),
    ],
)
def test_a_host_that_the_plan_sets_on_its_way_is_refused(host: str, sets_it: str) -> None:
    """Its default, or what is stored, is not where the request goes."""
    summary = parse_plan(
        plan(http(host) + sets_it, user_defined(h="good.example", h_1="good.example"))
    )
    verdict = judge(summary, {"h": "good.example", "X": "x"}, ["good.example"])
    assert verdict.unresolved == [host]


def test_a_property_that_has_nothing_to_do_with_a_host_changes_nothing() -> None:
    later = http("good.example", "/?a=${__setProperty(TOKEN,x)}")
    summary = parse_plan(plan(http("${__P(h,good.example)}") + later))
    assert judge(summary, {}, ["good.example"]).ok


def test_variables_that_refer_to_each_other_end() -> None:
    summary = parse_plan(plan(http("${A}"), user_defined(A="${B}", B="${A}")))
    assert judge(summary, {}, ["x.example"]).unresolved == ["${A}"]


def test_part_of_a_host_can_be_a_variable() -> None:
    summary = parse_plan(plan(http("api-${REGION}.example.com")))
    assert judge(summary, {"REGION": "eu"}, [".example.com"]).allowed == ["api-eu.example.com"]


def test_naming_no_target_is_not_permission() -> None:
    assert not judge(parse_plan(plan("")), {}, [".example.com"]).ok
