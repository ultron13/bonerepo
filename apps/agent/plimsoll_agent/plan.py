"""Giving a plan the variables it expects.

JMeter can be handed properties from outside, and not variables: -JTOKEN=x is
read as ${__P(TOKEN)}, while ${TOKEN} would be sent to the target as those
eight characters. A plan that already maps one to the other needs nothing. For
one that does not, the agent runs a copy with a single element added that does
the mapping. The copy holds names, never values.

The same copy is where a data file that no two users may share becomes a file for each,
and where a plan becomes one user's single pass for a check.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from xml.etree import ElementTree

from defusedxml.ElementTree import fromstring

from plimsoll_contracts.data import normal, own_file
from plimsoll_contracts.elements import element_name

DERIVED_SUFFIX = ".plimsoll.jmx"


def _property(parent: ElementTree.Element, tag: str, name: str, text: str = "") -> None:
    ElementTree.SubElement(parent, tag, {"name": name}).text = text


def with_variables(plan_xml: str, names: list[str]) -> str:
    root = fromstring(plan_xml)
    body = root.find("./hashTree/hashTree")
    if body is None:
        raise ValueError("The plan has no body to add variables to.")
    element = ElementTree.Element(
        "Arguments",
        {
            "guiclass": "ArgumentsPanel",
            "testclass": "Arguments",
            "testname": "Plimsoll variables",
            "enabled": "true",
        },
    )
    collection = ElementTree.SubElement(element, "collectionProp", {"name": "Arguments.arguments"})
    for name in names:
        entry = ElementTree.SubElement(
            collection, "elementProp", {"name": name, "elementType": "Argument"}
        )
        _property(entry, "stringProp", "Argument.name", name)
        _property(entry, "stringProp", "Argument.value", f"${{__P({name},)}}")
        _property(entry, "stringProp", "Argument.metadata", "=")
    # First, so that everything after it can refer to what it defines.
    body.insert(0, element)
    body.insert(1, ElementTree.Element("hashTree"))
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def with_own_files(plan_xml: str, paths: Collection[str]) -> str:
    """A file for each user in place of one for all: what JMeter's manual says to do for
    users that must not share, which nobody can do by hand for a number of users that is
    chosen when the run starts."""
    root = fromstring(plan_xml)
    wanted = {normal(path) for path in paths}
    for element in root.iter():
        if element_name(element.get("testclass", element.tag)) != "CSVDataSet":
            continue
        props = {prop.get("name"): prop for prop in element}
        filename = props.get("filename")
        if filename is None or normal(filename.text or "") not in wanted:
            continue
        filename.text = own_file(filename.text or "", "${__threadNum}")
        if (mode := props.get("shareMode")) is not None:
            element.remove(mode)
        _property(element, "stringProp", "shareMode", "shareMode.thread")
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


# What a recorder keeps. What is not named is left out.
RECORDED = (
    "time", "timestamp", "success", "label", "code", "message", "threadName", "dataType",
    "assertions", "subresults", "responseData", "samplerData", "xml", "responseHeaders",
    "requestHeaders", "responseDataOnError", "saveAssertionResultsFailureMessage", "url",
)  # fmt: skip


def once(plan_xml: str, recording: Path) -> str:
    """One user, one time through, whatever kind of thread group the plan has, with all
    that is said written down. What comes before and after the load is left as it is."""
    root = fromstring(plan_xml)
    body = root.find("./hashTree/hashTree")
    if body is None:
        raise ValueError("The plan has no body to add a recorder to.")
    for parent in root.iter("hashTree"):
        for at, element in enumerate(parent):
            kind = element_name(element.get("testclass", element.tag))
            if not kind.endswith("ThreadGroup") or kind in {"SetupThreadGroup", "PostThreadGroup"}:
                continue
            on_error = element.find("stringProp[@name='ThreadGroup.on_sample_error']")
            group = ElementTree.Element(
                "ThreadGroup",
                {
                    "guiclass": "ThreadGroupGui",
                    "testclass": "ThreadGroup",
                    "testname": element.get("testname", "Users"),
                    "enabled": element.get("enabled", "true"),
                },
            )
            loop = ElementTree.SubElement(
                group,
                "elementProp",
                {
                    "name": "ThreadGroup.main_controller",
                    "elementType": "LoopController",
                    "guiclass": "LoopControlPanel",
                    "testclass": "LoopController",
                },
            )
            _property(loop, "boolProp", "LoopController.continue_forever", "false")
            _property(loop, "stringProp", "LoopController.loops", "1")
            _property(group, "stringProp", "ThreadGroup.num_threads", "1")
            _property(group, "stringProp", "ThreadGroup.ramp_time", "0")
            _property(group, "boolProp", "ThreadGroup.scheduler", "false")
            # A plan that gives a user up after a failed login means it here too.
            wanted = on_error.text if on_error is not None else None
            _property(group, "stringProp", "ThreadGroup.on_sample_error", wanted or "continue")
            parent[at] = group
    recorder = ElementTree.Element(
        "ResultCollector",
        {
            "guiclass": "SimpleDataWriter",
            "testclass": "ResultCollector",
            "testname": "Plimsoll recorder",
            "enabled": "true",
        },
    )
    _property(recorder, "boolProp", "ResultCollector.error_logging", "false")
    kept = ElementTree.SubElement(recorder, "objProp")
    ElementTree.SubElement(kept, "name").text = "saveConfig"
    config = ElementTree.SubElement(kept, "value", {"class": "SampleSaveConfiguration"})
    for name in RECORDED:
        ElementTree.SubElement(config, name).text = "true"
    ElementTree.SubElement(config, "assertionsResultsToSave").text = "0"
    _property(recorder, "stringProp", "filename", str(recording))
    body.append(recorder)
    body.append(ElementTree.Element("hashTree"))
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def prepare(
    plan_file: Path,
    names: list[str],
    own_files: Collection[str] = (),
    recording: Path | None = None,
) -> Path:
    """The file to run: the plan itself, or a copy beside it, where the
    relative paths inside it still resolve."""
    if not names and not own_files and recording is None:
        return plan_file
    text = plan_file.read_text(errors="replace")
    if names:
        text = with_variables(text, names)
    if own_files:
        text = with_own_files(text, own_files)
    if recording is not None:
        text = once(text, recording)
    derived = plan_file.with_name(plan_file.name + DERIVED_SUFFIX)
    derived.write_text(text)
    return derived
