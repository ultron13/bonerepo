"""Reading one element of a plan, for everything that looks at plans."""

from __future__ import annotations

from xml.etree.ElementTree import Element


def name_of(element: Element) -> str:
    return element.get("testname", "").strip()


def props_of(element: Element) -> dict[str, str]:
    return {
        prop.get("name", ""): (prop.text or "").strip()
        for prop in element
        if prop.tag in {"stringProp", "intProp", "boolProp"}
    }
