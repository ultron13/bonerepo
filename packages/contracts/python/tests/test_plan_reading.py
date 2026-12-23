"""What a plan says, read by the one parser both gates use."""

from pathlib import Path

import pytest
from jmeter_plans import http, plan, user_defined

from plimsoll_contracts.jmx import PlanParseError, parse_plan, parse_plan_file

CSV = (
    '<CSVDataSet testclass="CSVDataSet" testname="Users">'
    '<stringProp name="filename">users.csv</stringProp>'
    '<stringProp name="variableNames">{names}</stringProp></CSVDataSet><hashTree/>'
)
EXTRACTOR = (
    '<RegexExtractor testclass="RegexExtractor" testname="Token">'
    '<stringProp name="RegexExtractor.refname">TOKEN</stringProp></RegexExtractor><hashTree/>'
)


def _hosts(text: str) -> list[str]:
    return [target.host for target in parse_plan(text).targets]


def test_names_the_plan_defines_are_not_asked_for() -> None:
    """Most real plans read a CSV and extract a token. Demanding a stored
    credential for each of those names meant most real plans could never run."""
    body = CSV.format(names="username,password") + user_defined(BASE="/shop")
    path = "${BASE}/${username}/${password}/${TOKEN}/${TOKEN_g1}/${API_KEY}"
    summary = parse_plan(plan(http(path="/" + path) + EXTRACTOR, body))
    assert summary.variables == ["API_KEY"]
    assert summary.undefined == ["API_KEY"]


def test_a_csv_can_name_its_columns_in_its_first_row(tmp_path: Path) -> None:
    (tmp_path / "users.csv").write_text("username,password\nada,x\n")
    (tmp_path / "plan.jmx").write_text(plan(http(path="/${username}"), CSV.format(names="")))
    assert parse_plan_file(tmp_path / "plan.jmx", tmp_path).variables == []


def test_a_property_without_a_default_is_asked_for_and_the_workload_is_not() -> None:
    body = user_defined(HOST="${__P(API_HOST,)}", REGION="${__P(region,eu)}")
    summary = parse_plan(plan(http("${HOST}"), body))
    assert summary.variables == ["API_HOST"]
    # The plan maps it already, so there is nothing for the agent to add.
    assert summary.undefined == []


def test_a_url_in_the_path_is_a_target() -> None:
    """JMeter uses it whole and ignores the host, so a check that read only the
    host approved one place and sent the traffic to another."""
    assert _hosts(plan(http(path="https://victim.example:8443/x"))) == [
        "demo-target",
        "victim.example",
    ]
    assert "victim.example" in _hosts(plan(http(path="HTTP://user@victim.example?x")))


def test_a_path_that_might_become_a_url_is_reported() -> None:
    assert "${path}" in _hosts(plan(http(path="${path}")))
    assert _hosts(plan(http(path="/${path}"))) == ["demo-target"]


def test_a_proxy_and_a_plain_socket_are_targets() -> None:
    tcp = (
        '<TCPSampler testclass="TCPSampler" testname="Raw">'
        '<stringProp name="TCPSampler.server">10.0.0.9</stringProp></TCPSampler><hashTree/>'
    )
    proxied = http().replace(
        "</HTTPSamplerProxy>",
        '<stringProp name="HTTPSampler.proxyHost">proxy.example</stringProp></HTTPSamplerProxy>',
    )
    assert _hosts(plan(tcp + proxied)) == ["10.0.0.9", "demo-target", "proxy.example"]


def test_an_element_without_a_testclass_is_still_read() -> None:
    bare = http("victim.example").replace(' testclass="HTTPSamplerProxy"', "")
    assert _hosts(plan(bare)) == ["victim.example"]


def test_disabled_elements_and_what_is_under_them_do_not_run() -> None:
    group = '<GenericController testclass="GenericController" enabled="false"/>'
    text = plan(
        http() + http("old.example", enabled="false") + f"{group}<hashTree>{http('a.b')}</hashTree>"
    )
    assert _hosts(text) == ["demo-target"]


def test_every_set_of_defaults_is_checked() -> None:
    defaults = "".join(
        '<ConfigTestElement testclass="ConfigTestElement">'
        f'<stringProp name="HTTPSampler.domain">{host}</stringProp></ConfigTestElement><hashTree/>'
        for host in ("first.example", "second.example")
    )
    assert _hosts(plan(http(""), defaults)) == ["first.example", "second.example"]


def test_scripts_and_unknown_samplers_are_named() -> None:
    script = '<JSR223Sampler testclass="JSR223Sampler" testname="Sneaky"/><hashTree/>'
    exotic = '<KafkaSampler testclass="com.acme.KafkaSampler" testname="Topic"/><hashTree/>'
    assert [item.name for item in parse_plan(plan(script + exotic)).risky] == ["Sneaky", "Topic"]


def test_a_plan_that_ignores_the_workload_says_so() -> None:
    assert parse_plan(plan(http())).workload_problems == []
    assert "'Users'" in parse_plan(plan(http(), threads="50")).workload_problems[0]
    second = (
        '<ThreadGroup testclass="ThreadGroup" testname="More">'
        '<stringProp name="ThreadGroup.num_threads">${__P(threads,1)}</stringProp>'
        "</ThreadGroup><hashTree/>"
    )
    assert "each start every virtual user" in " ".join(
        parse_plan(plan(http(), second)).workload_problems
    )


@pytest.mark.parametrize("text", ["<html/>", "<jmeterTestPlan>", "not xml"])
def test_what_is_not_a_plan_is_refused(text: str) -> None:
    with pytest.raises(PlanParseError):
        parse_plan(text)


@pytest.mark.parametrize("port", ["\u00b2", "9" * 5000])
def test_a_port_that_is_not_one_is_not_a_crash(port: str) -> None:
    text = plan(
        http().replace(
            "</HTTPSamplerProxy>",
            f'<stringProp name="HTTPSampler.port">{port}</stringProp></HTTPSamplerProxy>',
        )
    )
    assert parse_plan(text).targets[0].port is None


def test_a_plan_that_links_out_of_its_repository_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "secret.jmx"
    outside.write_text(plan(http()))
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "plan.jmx").symlink_to(outside)
    with pytest.raises(PlanParseError, match="outside"):
        parse_plan_file(tmp_path / "repo" / "plan.jmx", tmp_path / "repo")
