"""JUnit XML, the format every CI system can already show."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from plimsoll_cli.outcome import Exit, Outcome

# XML 1.0 has no way to write these, and a file holding one is refused whole.
UNWRITABLE = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _seconds(run: dict[str, Any] | None) -> str:
    if not run or not run.get("startedAt") or not run.get("endedAt"):
        return "0"
    started, ended = (datetime.fromisoformat(run[key]) for key in ("startedAt", "endedAt"))
    return f"{max(0.0, (ended - started).total_seconds()):.0f}"


def render(name: str, outcome: Outcome, run: dict[str, Any] | None) -> bytes:
    """One case for the run itself and one for each limit.

    A failure is a limit that was broken; an error is something that stopped the
    question being answered. The file has either exactly when the command exits
    with something other than 0, so the report and the build agree.
    """

    def clean(text: str) -> str:
        return UNWRITABLE.sub("?", text)

    cases = [("The run gave a result", "", "")]
    if outcome.code not in {Exit.PASSED, Exit.BROKE_A_LIMIT}:
        cases = [("The run gave a result", "error", outcome.reason)]
    for rule in outcome.rules:
        kind = {"FAIL": "failure", "SKIPPED": "skipped"}.get(rule.verdict, "")
        note = rule.detail if rule.verdict != "WARNING" else f"Warning: {rule.detail}"
        cases.append((rule.name, kind, note))

    def count(kind: str) -> str:
        return str(sum(case[1] == kind for case in cases))

    totals = {
        "tests": str(len(cases)),
        "failures": count("failure"),
        "errors": count("error"),
        "skipped": count("skipped"),
        "time": _seconds(run),
    }
    root = ElementTree.Element("testsuites", totals)
    suite = ElementTree.SubElement(root, "testsuite", {"name": clean(name), **totals})
    for title, kind, note in cases:
        case = ElementTree.SubElement(
            suite, "testcase", {"classname": clean(f"plimsoll.{name}"), "name": clean(title)}
        )
        if kind:
            ElementTree.SubElement(case, kind, {"message": clean(note)}).text = clean(note)
        elif note:
            ElementTree.SubElement(case, "system-out").text = clean(note)
    return bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def write(path: Path, name: str, outcome: Outcome, run: dict[str, Any] | None) -> None:
    path.write_bytes(render(name, outcome, run))
