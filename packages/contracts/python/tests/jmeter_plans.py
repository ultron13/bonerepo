"""Plans written the way JMeter writes them, small enough to read."""

from __future__ import annotations

THREADS = "${__P(threads,1)}"
TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2"><hashTree>
<TestPlan testclass="TestPlan" testname="Plan"/><hashTree>
{body}
<ThreadGroup testclass="ThreadGroup" testname="Users">
  <stringProp name="ThreadGroup.num_threads">{threads}</stringProp>
</ThreadGroup><hashTree>{samplers}</hashTree>
</hashTree></hashTree></jmeterTestPlan>"""


def plan(samplers: str, body: str = "", threads: str = THREADS) -> str:
    return TEMPLATE.format(body=body, threads=threads, samplers=samplers)


def http(host: str = "demo-target", path: str = "/", **attributes: str) -> str:
    extra = "".join(f' {name}="{value}"' for name, value in attributes.items())
    return (
        f'<HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="Request"{extra}>'
        f'<stringProp name="HTTPSampler.domain">{host}</stringProp>'
        f'<stringProp name="HTTPSampler.path">{path}</stringProp>'
        "</HTTPSamplerProxy><hashTree/>"
    )


def user_defined(**values: str) -> str:
    entries = "".join(
        f'<elementProp name="{name}" elementType="Argument">'
        f'<stringProp name="Argument.name">{name}</stringProp>'
        f'<stringProp name="Argument.value">{value}</stringProp></elementProp>'
        for name, value in values.items()
    )
    return (
        '<Arguments testclass="Arguments" testname="Variables">'
        f'<collectionProp name="Arguments.arguments">{entries}</collectionProp>'
        "</Arguments><hashTree/>"
    )
