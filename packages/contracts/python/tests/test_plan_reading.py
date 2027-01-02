"""What a plan says, read by the one parser both gates use."""

from pathlib import Path

import pytest
from jmeter_plans import http, plan, user_defined

from plimsoll_contracts.elements import CONTAINED, element_name
from plimsoll_contracts.jmx import PlanParseError, parse_plan, parse_plan_file
from plimsoll_contracts.targets import reachable, refused_elements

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


def _module(*path: str) -> str:
    names = "".join(f'<stringProp name="{n}">{part}</stringProp>' for n, part in enumerate(path))
    return (
        '<ModuleController testclass="ModuleController" testname="Module">'
        f'<collectionProp name="ModuleController.node_path">{names}</collectionProp>'
        "</ModuleController><hashTree/>"
    )


def _off(name: str, inside: str, kind: str = "GenericController", enabled: str = "false") -> str:
    return (
        f'<{kind} testclass="{kind}" testname="{name}" enabled="{enabled}"/>'
        f"<hashTree>{inside}</hashTree>"
    )


SIGN_IN = ("Test Plan", "Plan", "Users", "Sign in")
AWAY_FROM_HERE = http("victim.example")


@pytest.mark.parametrize(
    "part",
    [
        _off("Sign in", AWAY_FROM_HERE),
        _off("Old", _off("Sign in", AWAY_FROM_HERE)),
        # On, in something that is off.
        _off("Old", _off("Sign in", AWAY_FROM_HERE, enabled="true"), "ThreadGroup"),
        # One that is itself a thread group, or a request.
        _off("Sign in", AWAY_FROM_HERE, "ThreadGroup"),
        http("victim.example", enabled="false").replace('"Request"', '"Sign in"'),
    ],
)
def test_what_a_module_controller_runs_is_read_although_it_is_off(part: str) -> None:
    """JMeter switches it on. It ran without its targets having been looked at."""
    found = parse_plan(plan(http() + _module(*SIGN_IN), part))
    assert "victim.example" in {target.host for target in found.targets}
    assert found.workload_problems == []
    assert found.thread_groups == ["Users"]


def test_a_program_that_a_module_controller_would_start_is_refused() -> None:
    part = _off("Sign in", _elements("SystemSampler"))
    assert parse_plan(plan(http(), part)).refused == []
    [refused] = parse_plan(plan(http() + _module(*SIGN_IN), part)).refused
    assert refused.testclass == "SystemSampler"


def test_what_no_module_controller_runs_stays_out_of_it() -> None:
    part = _off("Old", AWAY_FROM_HERE) + _off(
        "Sign in", http("login.example") + http("old.example", enabled="false")
    )
    assert _hosts(plan(http() + _module(*SIGN_IN), part)) == ["demo-target", "login.example"]


@pytest.mark.parametrize(
    "path",
    ["", '<collectionProp name="ModuleController.node_path"/>'],
)
def test_one_that_does_not_say_what_it_runs_may_run_anything(path: str) -> None:
    module = (
        '<ModuleController testclass="ModuleController" testname="Module">'
        f"{path}</ModuleController><hashTree/>"
    )
    text = plan(http() + module, _off("Old", AWAY_FROM_HERE))
    assert _hosts(text) == ["demo-target", "victim.example"]


def test_a_path_with_a_number_in_it_may_be_any_part() -> None:
    """JMeter writes texts. Of `05` in a number it makes 5, and ran a part that was not read."""
    module = _module(*SIGN_IN[:3], "05").replace(
        '<stringProp name="3">05</stringProp>', '<intProp name="3">05</intProp>'
    )
    text = plan(http() + module, _off("5", AWAY_FROM_HERE))
    assert _hosts(text) == ["demo-target", "victim.example"]


def test_a_name_is_given_once() -> None:
    """The second one would be JMeter's, and the first is the one that is read."""
    renamed = _off("Harmless", AWAY_FROM_HERE).replace(
        '"false"/>',
        '"false"><stringProp name="TestElement.name">Sign in</stringProp></GenericController>',
    )
    with pytest.raises(PlanParseError, match=r"sets TestElement\.name as a property"):
        parse_plan(plan(http() + _module(*SIGN_IN), renamed))


def test_every_set_of_defaults_is_checked() -> None:
    defaults = "".join(
        '<ConfigTestElement testclass="ConfigTestElement">'
        f'<stringProp name="HTTPSampler.domain">{host}</stringProp></ConfigTestElement><hashTree/>'
        for host in ("first.example", "second.example")
    )
    assert _hosts(plan(http(""), defaults)) == ["first.example", "second.example"]


def _elements(*names: str) -> str:
    return "".join(f'<{n} testclass="{n}" testname="Odd"/><hashTree/>' for n in names)


def test_what_goes_somewhere_the_plan_does_not_say_is_named() -> None:
    found = parse_plan(plan(_elements("JSR223Sampler", "JDBCDataSource", "BackendListener")))
    assert {item.testclass for item in found.risky} == {
        "JSR223Sampler",
        "JDBCDataSource",
        "BackendListener",
    }
    assert found.refused == []
    # A script in a field that looks like a value.
    field = http().replace("demo-target", "demo-target${__groovy(1)}")
    assert [item.name for item in parse_plan(plan(field)).risky] == ["__groovy"]


@pytest.mark.parametrize(
    "name",
    ["com.acme.KafkaSampler", "SystemSampler", "IncludeController", "SomethingNew"],
)
def test_what_nobody_has_looked_at_needs_permission_by_name(name: str) -> None:
    summary = parse_plan(plan(http() + _elements(name)))
    assert [item.testclass for item in summary.refused] == [name]
    assert len(refused_elements(summary, [])) == 1
    assert "'Odd'" in refused_elements(summary, [])[0]
    assert refused_elements(summary, ["Another"]) != []
    assert refused_elements(summary, [name]) == []


def test_an_ordinary_plan_needs_no_permission() -> None:
    ordinary = _elements(
        "TransactionController", "CookieManager", "CSVDataSet", "ConstantTimer",
        "JSONPostProcessor", "ResponseAssertion", "ResultCollector", "DebugSampler",
    )  # fmt: skip
    summary = parse_plan(plan(http() + ordinary))
    assert (summary.refused, summary.risky) == ([], [])


def test_a_class_is_the_same_by_its_full_name() -> None:
    full = "org.apache.jmeter.protocol.http.sampler.HTTPSamplerProxy"
    text = plan(
        http("other.example").replace('testclass="HTTPSamplerProxy"', f'testclass="{full}"')
    )
    assert "other.example" in _hosts(text)
    assert parse_plan(text).refused == []
    assert element_name("org.apache.jmeter.protocol.jdbc.config.DataSourceElement") in CONTAINED


def test_defaults_and_fixed_addresses_are_hosts_too() -> None:
    defaults = (
        '<ConfigTestElement testclass="ConfigTestElement">'
        '<stringProp name="TCPSampler.server">tcp.example</stringProp>'
        "</ConfigTestElement><hashTree/>"
        '<DNSCacheManager testclass="DNSCacheManager">'
        '<collectionProp name="DNSCacheManager.hosts">'
        '<elementProp name="demo-target" elementType="StaticHost">'
        '<stringProp name="StaticHost.Address">203.0.113.9</stringProp></elementProp>'
        "</collectionProp></DNSCacheManager><hashTree/>"
    )
    assert set(_hosts(plan(http(), defaults))) == {"demo-target", "tcp.example", "203.0.113.9"}


def test_what_the_network_is_told() -> None:
    hosts, networks = reachable(
        ["shop.example.com", "203.0.113.7"],
        [".example.com", "Login.Example.org", "10.20.0.0/16", "localhost"],
    )
    # A suffix cannot be listed, and a blocked name is never let through.
    assert hosts == ["203.0.113.7", "login.example.org", "shop.example.com"]
    assert networks == ["10.20.0.0/16"]


def test_a_plan_that_ignores_the_workload_says_so() -> None:
    assert parse_plan(plan(http())).workload_problems == []
    assert "'Users'" in parse_plan(plan(http(), threads="50")).workload_problems[0]
    second = (
        '<ThreadGroup testclass="ThreadGroup" testname="More">'
        '<stringProp name="ThreadGroup.num_threads">${__P(threads,1)}</stringProp>'
        "</ThreadGroup><hashTree/>"
    )
    assert "each start all of it" in " ".join(parse_plan(plan(http(), second)).workload_problems)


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


SHOP = http("shop.example.com")
AWAY = '<stringProp name="HTTPSampler.domain">victim.example</stringProp>'
# Each is loaded by JMeter as something that whoever reads it otherwise does not see.
OTHERWISE = {
    "a process that calls itself harmless": '<SystemSampler testclass="DebugSampler"/>',
    "the same with the full name of a class": (
        '<SystemSampler testclass="org.apache.jmeter.sampler.DebugSampler"/>'
    ),
    "a class that overrules the tag": '<DebugSampler class="SystemSampler"/>',
    "a tree that is an element": '<DebugSampler/><hashTree class="SystemSampler"/>',
    "a part that is somewhere else": '<HTTPSamplerProxy reference="../DebugSampler"/>',
    "one that is off and turns itself on": (
        f'<HTTPSamplerProxy enabled="false">{AWAY}'
        '<boolProp name="TestElement.enabled">true</boolProp></HTTPSamplerProxy>'
    ),
    "the same with a number": (
        f'<HTTPSamplerProxy enabled="false">{AWAY}'
        "<doubleProp><name>TestElement.enabled</name><value>1.0</value></doubleProp>"
        "</HTTPSamplerProxy>"
    ),
    "a host that is an element with a name": (
        '<HTTPSamplerProxy><elementProp name="HTTPSampler.domain" '
        'elementType="ConfigTestElement" testname="victim.example"/></HTTPSamplerProxy>'
    ),
    "a property by its class": (
        "<HTTPSamplerProxy><org.apache.jmeter.testelement.property.StringProperty "
        'name="HTTPSampler.domain">victim.example'
        "</org.apache.jmeter.testelement.property.StringProperty></HTTPSamplerProxy>"
    ),
}


@pytest.mark.parametrize("element", OTHERWISE.values(), ids=OTHERWISE.keys())
def test_a_plan_that_jmeter_would_read_otherwise_is_refused(element: str) -> None:
    with pytest.raises(PlanParseError, match="not written as JMeter writes one"):
        parse_plan(plan(f"{SHOP}{element}<hashTree/>"))


def test_names_and_values_that_are_encoded_are_refused() -> None:
    with pytest.raises(PlanParseError, match=r"format of 1\.0"):
        parse_plan(plan(SHOP).replace('version="1.2"', 'version="1.0"'))


def test_what_a_listener_saves_has_a_class_and_is_fine() -> None:
    listener = (
        '<ResultCollector testclass="ResultCollector" testname="Tree"><objProp>'
        '<name>saveConfig</name><value class="SampleSaveConfiguration"><time>true</time></value>'
        "</objProp></ResultCollector><hashTree/>"
    )
    assert parse_plan(plan(SHOP + listener)).refused == []


def test_an_element_that_was_renamed_is_what_it_is_now() -> None:
    old = (
        '<ConfigTestElement guiclass="org.apache.jmeter.protocol.jdbc.config.gui.DbConfigGui" '
        'testclass="ConfigTestElement" testname="Old"/><hashTree/>'
    )
    assert [item.testclass for item in parse_plan(plan(SHOP + old)).risky] == ["JDBCDataSource"]


@pytest.mark.parametrize("path", ["${S}", "h${S}", "http${S}", "HTTPS:/${S}"])
def test_a_path_that_may_become_an_address_has_to_be_known(path: str) -> None:
    assert path in _hosts(plan(http("shop.example.com", path)))


def test_a_path_that_cannot_is_only_a_path() -> None:
    for path in ("/${S}", "cart/${S}", "help${S}"):
        assert _hosts(plan(http("shop.example.com", path))) == ["shop.example.com"]


def test_a_variable_is_defined_by_an_argument_of_any_type() -> None:
    body = user_defined(HOST="victim.example").replace('"Argument"', '"HTTPArgument"')
    assert parse_plan(plan(http("${HOST}"), body)).defined == {"HOST": "victim.example"}


def test_what_only_prepares_or_cleans_up_is_told_apart() -> None:
    def group(testclass: str, name: str) -> str:
        return f'<{testclass} testclass="{testclass}" testname="{name}"/><hashTree/>'

    found = parse_plan(
        plan(http(), group("SetupThreadGroup", "Prepare") + group("PostThreadGroup", "Clean up"))
    )
    assert found.aside_groups == ["Clean up", "Prepare"]
    assert found.thread_groups == ["Clean up", "Prepare", "Users"]
    # Nobody could say whose a request was.
    assert parse_plan(plan(http(), group("SetupThreadGroup", "Users"))).aside_groups == []
