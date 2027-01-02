"""Reading one element of a plan, for everything that looks at plans.

JMeter's loader takes more than its saver writes. It knows an element by its tag, and
`testclass` is only a note to it. A tag can be overruled by a `class`, a part can stand
somewhere else and be referred to, and a property can switch on what an attribute
switched off. Following all of that here would be a second loader, to be kept the same as
JMeter's for ever. So a plan has to be written as JMeter writes it, and is refused if not.
Every plan in the source of JMeter 5.6.3 is.
"""

from __future__ import annotations

from xml.etree.ElementTree import Element

from plimsoll_contracts.elements import element_name

SIMPLE = {"stringProp", "intProp", "longProp", "boolProp"}
PROPERTIES = SIMPLE | {
    "collectionProp",
    "doubleProp",
    "elementProp",
    "FloatProperty",
    "mapProp",
    "objProp",
}
# What a listener saves is the one thing that JMeter writes with a class.
WITH_A_CLASS = ("value", "SampleSaveConfiguration")
# They are attributes of an element, and as properties they would overrule them.
ATTRIBUTES = {
    "TestElement.enabled",
    "TestElement.gui_class",
    "TestElement.name",
    "TestElement.test_class",
}
# Read as text by whatever connects. Any other kind of property has a text as well.
ADDRESSES = (
    "HTTPSampler.domain",
    "HTTPSampler.path",
    "HTTPSampler.port",
    "HTTPSampler.protocol",
    "HTTPSampler.proxyHost",
    "TCPSampler.server",
    "FTPSampler.server",
    "SMTPSampler.server",
    "servername",
    "StaticHost.Address",
)
# Saved long ago as settings, and loaded as a connection.
DATABASE_SETTINGS = ("DbConfigGui", "PoolConfigGui")


def name_of(element: Element) -> str:
    return element.get("testname", "").strip()


def _tag(element: Element) -> str:
    # A tag cannot have every character of a class, so two are written differently.
    return "$".join(part.replace("__", "_") for part in element.tag.split("_-"))


def class_of(element: Element) -> str:
    """The element that JMeter makes of it."""
    name = element_name(_tag(element))
    if name == "ConfigTestElement" and element.get("guiclass", "").endswith(DATABASE_SETTINGS):
        return "JDBCDataSource"
    return name


def props_of(element: Element) -> dict[str, str]:
    return {
        prop.get("name", ""): (prop.text or "").strip() for prop in element if prop.tag in SIMPLE
    }


def _property_name(prop: Element) -> str:
    # A number with a fraction is saved with its name inside.
    return prop.get("name") or (prop.findtext("name") or "").strip()


def _in_an_element(element: Element) -> str | None:
    noted = element.get("testclass")
    if noted is not None and element_name(noted) != element_name(_tag(element)):
        return f"is a {_tag(element)} and calls itself a {noted}"
    for prop in element:
        if prop.tag not in PROPERTIES:
            return f"has a {prop.tag!r} where a property belongs"
        if _property_name(prop) in ATTRIBUTES:
            return f"sets {_property_name(prop)} as a property"
    return None


def _elements(tree: Element) -> list[Element]:
    return [
        found
        for child in tree
        for found in (_elements(child) if child.tag == "hashTree" else [child])
    ]


def not_as_saved(root: Element) -> str | None:
    """How this differs from what JMeter would have written, or None."""
    if root.get("version") == "1.0":
        return "it is in the format of 1.0, where names and values are encoded"
    for part in root.iter():
        if "reference" in part.attrib:
            return f"a {part.tag} refers to another part of the plan"
        if "class" in part.attrib and (part.tag, part.get("class")) != WITH_A_CLASS:
            return f"a {part.tag} says it is a {part.get('class')}"
        if part.tag not in SIMPLE and _property_name(part) in ADDRESSES:
            return f"{_property_name(part)} is a {part.tag} and not a text"
    for element in _elements(root):
        if (wrong := _in_an_element(element)) is not None:
            return f"{name_of(element) or 'an element without a name'!r} {wrong}"
    return None
