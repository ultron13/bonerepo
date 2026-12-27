"""One user, once through the plan, and everything that was said.

A load test keeps a line for each request. That says a login failed and not what the
server answered, which is what somebody writing a plan needs. So for a check the plan is
run with a recorder in it, and what it wrote becomes a short report.

The recording itself never leaves this container. In it are passwords and sessions,
stored ones and ones the target made up a moment ago.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from plimsoll_agent.scrub import Scrubber
from plimsoll_contracts.check import (
    LONGEST_TEXT,
    MOST_LOG_LINES,
    MOST_PROBLEMS,
    MOST_STEPS,
    CheckProblem,
    CheckReport,
    CheckStep,
)

HIDDEN = "[hidden]"
# Read of one body at most, so that a download does not take a minute to look through.
MOST_READ = 256 * 1024
# Kept for steps that worked. The rest is for ones that did not, which may come last.
FIRST_STEPS = MOST_STEPS // 2

# No longer than a name is: what is looked through may be one endless word.
_NAMED = r"[\w.\-]{0,64}(?:passw|pwd|secret|token|api[_-]?key|credential|session|jwt)[\w.\-]{0,64}"
_HEADER = re.compile(
    rf"^((?:{_NAMED}|(?:proxy-)?authorization|(?:set-)?cookie2?|x-auth[\w-]*))[ \t]*:.*$",
    re.IGNORECASE | re.MULTILINE,
)
_IN_JSON = re.compile(
    rf'("{_NAMED}"\s*:\s*)("(?:[^"\\]|\\.)*(?:"|$)|[^\s,\}}\]"\[{{][^\s,\}}\]]*)', re.IGNORECASE
)
_IN_FORM = re.compile(rf"(?<![\w.\-])({_NAMED}=)[^&\s\"'<>]+", re.IGNORECASE)
_IN_XML = re.compile(rf"(<({_NAMED})(?:\s[^<>]{{0,200}})?>)[^<]+", re.IGNORECASE)
_BEARER = re.compile(r"\b(Bearer|Basic)\s+[\w.~+/=\-]{8,}", re.IGNORECASE)
# JMeter writes characters that XML has no way to hold.
_REFERENCE = re.compile(r"&#(x[0-9a-fA-F]+|[0-9]+);")


def _writable(match: re.Match[str]) -> str:
    said = match.group(1)
    code = int(said[1:], 16) if said[0] == "x" else int(said)
    fine = code in (9, 10, 13) or 0x20 <= code < 0xD800 or 0xE000 <= code < 0xFFFE
    return match.group() if fine or 0x10000 <= code <= 0x10FFFF else "\ufffd"


def hide(text: str) -> str:
    """What is a secret by its name, whoever made it up."""
    text = _HEADER.sub(rf"\1: {HIDDEN}", text)
    text = _IN_JSON.sub(rf'\1"{HIDDEN}"', text)
    text = _IN_FORM.sub(rf"\1{HIDDEN}", text)
    text = _IN_XML.sub(rf"\1{HIDDEN}", text)
    return _BEARER.sub(rf"\1 {HIDDEN}", text)


class _Reader:
    def __init__(self, scrubber: Scrubber) -> None:
        self._scrubber = scrubber
        self.report = CheckReport(finished=False)

    def _clean(self, text: str | None, most: int = LONGEST_TEXT) -> tuple[str, bool]:
        """Cleaned before it is cut, or half of a stored value would stay."""
        text = text or ""
        clean = hide(self._scrubber.text(text[:MOST_READ])).strip()
        return clean[:most], len(clean) > most or len(text) > MOST_READ

    def _line(self, text: str | None) -> str:
        return self._clean(text, 1_000)[0]

    def take(self, element: ElementTree.Element) -> None:
        inner = [item for item in element if item.tag in ("httpSample", "sample")]
        if element.tag == "sample":
            # A transaction that is one with its requests.
            for item in inner:
                self.take(item)
        ok = element.get("s") == "true"
        self.report.total += 1
        self.report.failed += not ok
        room = MOST_STEPS if not ok else FIRST_STEPS
        if len(self.report.steps) >= room:
            return
        found = {item.tag: item.text for item in element}
        texts = {
            "url": self._clean(found.get("java.net.URL")),
            "request_headers": self._clean(found.get("requestHeader")),
            "request_body": self._clean(found.get("queryString") or found.get("samplerData")),
            "response_headers": self._clean(found.get("responseHeader")),
            "response_body": self._clean(found.get("responseData")),
        }
        self.report.steps.append(
            CheckStep(
                name=self._line(element.get("lb")),
                ok=ok,
                code=self._line(element.get("rc")),
                message=self._line(element.get("rm")),
                elapsed_ms=int(element.get("t") or 0),
                method=self._line(found.get("method")),
                problems=[
                    CheckProblem(
                        name=self._line(item.findtext("name")),
                        message=self._clean(item.findtext("failureMessage"))[0],
                    )
                    for item in element.findall("assertionResult")
                    if "true" in (item.findtext("failure"), item.findtext("error"))
                ][:MOST_PROBLEMS],
                cut=any(cut for _, cut in texts.values()),
                **{name: text for name, (text, _) in texts.items()},
            )
        )


def _top_level(recording: Path) -> Iterator[ElementTree.Element | None]:
    """Each request as it was recorded, and None when the recording was closed."""
    # Written by the engine in this container, which puts no entities in it: what a
    # target answered is text inside.
    parser: Any = ElementTree.XMLPullParser(["start", "end"])
    open_ones: list[ElementTree.Element] = []
    with recording.open(errors="replace") as lines:
        for line in lines:
            parser.feed(_REFERENCE.sub(_writable, line))
            for event, element in parser.read_events():
                if event == "start":
                    open_ones.append(element)
                    continue
                open_ones.pop()
                if len(open_ones) == 1:
                    yield element
                    # Read, and let go: a recording can be large.
                    open_ones[0].clear()
                elif not open_ones:
                    yield None


def _complaints(log: Path) -> Iterator[str]:
    with log.open(errors="replace") as lines:
        for line in lines:
            if " ERROR " in line or " WARN " in line:
                yield line


def read(recording: Path, log: Path, scrubber: Scrubber) -> CheckReport:
    """What can be read of them. A run that was cut off leaves half a file."""
    reader = _Reader(scrubber)
    report = reader.report
    try:
        for element in _top_level(recording):
            if element is None:
                report.finished = True
            elif element.tag in ("httpSample", "sample"):
                reader.take(element)
    except (OSError, ElementTree.ParseError):
        report.finished = False
    try:
        for line in _complaints(log):
            if len(report.log) == MOST_LOG_LINES:
                break
            report.log.append(reader._line(line))
    except OSError:
        pass
    return report
