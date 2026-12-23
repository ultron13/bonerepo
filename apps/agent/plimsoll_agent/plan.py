"""Giving a plan the variables it expects.

JMeter can be handed properties from outside, and not variables: -JTOKEN=x is
read as ${__P(TOKEN)}, while ${TOKEN} would be sent to the target as those
eight characters. A plan that already maps one to the other needs nothing. For
one that does not, the agent runs a copy with a single element added that does
the mapping. The copy holds names, never values.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

from defusedxml.ElementTree import fromstring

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


def prepare(plan_file: Path, names: list[str]) -> Path:
    """The file to run: the plan itself, or a copy beside it, where the
    relative paths inside it still resolve."""
    if not names:
        return plan_file
    derived = plan_file.with_name(plan_file.name + DERIVED_SUFFIX)
    derived.write_text(with_variables(plan_file.read_text(errors="replace"), names))
    return derived
