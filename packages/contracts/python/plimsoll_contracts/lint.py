"""What makes a plan measure something else than it looks like it does.

None of this stops a run: a plan may have its reasons. So each is said only where it is
known to matter in a run without a screen, once for each kind, with the names of the
elements and what to do. A result viewer that writes no file, for one, does nothing there,
and nothing is said of it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from xml.etree.ElementTree import Element

from pydantic import BaseModel

from plimsoll_contracts.elements import HTTP_SAMPLERS, element_name
from plimsoll_contracts.tree import name_of, props_of

NAMED = 3
LONGEST = 80
BEFORE_AND_AFTER = {"SetupThreadGroup", "PostThreadGroup"}
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# Everything but a property, which is the same for the whole run.
FUNCTION = re.compile(r"\$\{__(?!P\b|property\b)\w+")


class Advice(BaseModel):
    code: str
    message: str


@dataclass(frozen=True)
class _Placed:
    element: Element
    kind: str
    # The thread group it is in, by number, or None for what is outside them all.
    group: int | None

    @property
    def name(self) -> str:
        return name_of(self.element) or self.kind


def _kind(element: Element) -> str:
    return element_name(element.get("testclass", element.tag))


def _placed(tree: Element, group: int | None = None) -> Iterator[_Placed]:
    """What JMeter would run, with the thread group around it."""
    inside, skip = group, False
    for child in tree:
        if child.tag == "hashTree":
            if not skip:
                yield from _placed(child, inside)
            skip = False
            continue
        skip = child.get("enabled") == "false"
        if skip:
            continue
        kind = _kind(child)
        inside = id(child) if kind.endswith("ThreadGroup") else group
        yield _Placed(child, kind, inside)


def _names(items: Iterable[str]) -> str:
    found = sorted({item if len(item) <= LONGEST else f"{item[:LONGEST]}…" for item in items})
    more = f" and {len(found) - NAMED} more" if len(found) > NAMED else ""
    return ", ".join(f'"{name}"' for name in found[:NAMED]) + more


def _verb(items: Collection[str], one: str, several: str) -> str:
    return one if len(set(items)) == 1 else several


def _pauses(item: _Placed) -> bool:
    # A synchronizing timer gathers users to go at once. It is the opposite of a pause.
    return (item.kind.endswith("Timer") and item.kind != "SyncTimer") or (
        item.kind == "TestAction" and props_of(item.element).get("ActionProcessor.action") == "1"
    )


def _files(found: list[_Placed]) -> Iterator[Advice]:
    """Listeners that write a file. Without one they do nothing in a run."""
    answers: list[str] = []
    others: list[str] = []
    for item in found:
        props = props_of(item.element)
        if item.kind == "ResultSaver":
            if props.get("FileSaver.errorsonly") != "true":
                answers.append(item.name)
        elif item.kind == "ResultCollector" and props.get("filename"):
            keeps = item.element.findtext("./objProp/value/responseData") == "true"
            only_errors = props.get("ResultCollector.error_logging") == "true"
            (answers if keeps and not only_errors else others).append(item.name)
    if answers:
        yield Advice(
            code="ANSWERS_SAVED",
            message=f"{_names(answers)} {_verb(answers, 'writes', 'write')} every answer to a "
            "file. That takes time and disk from the generator, which can become the limit "
            "itself, and the file is gone when the run ends. Turn it off. A check run shows the "
            "answers.",
        )
    if others:
        yield Advice(
            code="RESULTS_WRITTEN_TWICE",
            message=f"{_names(others)} {_verb(others, 'writes', 'write')} a results file of its "
            "own, which is gone when the run ends. Turn it off. Every run keeps its results.jtl.",
        )


def _groups(found: list[_Placed]) -> Iterator[Advice]:
    pauses = {item.group for item in found if _pauses(item)}
    hurried: list[str] = []
    ending: list[str] = []
    for item in found:
        if not item.kind.endswith("ThreadGroup") or item.kind in BEFORE_AND_AFTER:
            continue
        if item.kind == "OpenModelThreadGroup":
            # They come when they come, whatever the plan does between requests.
            continue
        # Outside every group, it holds for all of them.
        if not pauses & {None, item.group}:
            hurried.append(item.name)
        for loop in item.element.findall("elementProp"):
            props = props_of(loop)
            loops = props.get("LoopController.loops", "")
            if loops.isdecimal() and props.get("LoopController.continue_forever") != "true":
                ending.append(item.name)
    if hurried:
        yield Advice(
            code="NO_PAUSE",
            message=f"Users of {_names(hurried)} never pause. Each asks again the moment it has "
            "an answer, so a hundred of them are far more load than a hundred people. Add a "
            "timer, or ask for a rate of new users.",
        )
    if ending:
        yield Advice(
            code="ENDS_EARLY",
            message=f"Users of {_names(ending)} leave after going through the plan a set number "
            "of times, however long the test is. The rest of it has less load, or none. Set the "
            "loop count to infinite.",
        )


def _runs(tree: Element) -> Iterator[tuple[Element, Element | None]]:
    """What JMeter would run at this level, each with what is under it."""
    level = list(tree)
    for at, child in enumerate(level):
        if child.tag == "hashTree" or child.get("enabled") == "false":
            continue
        after = level[at + 1] if at + 1 < len(level) else None
        yield child, after if after is not None and after.tag == "hashTree" else None


def _counting(tree: Element, counting: list[str], *, paused: bool = False) -> tuple[bool, bool]:
    """Adds the transactions that take a pause for an answer. A timer holds for everything
    beside it and under what is beside it, so one around a transaction is waited for inside.

    Whether anything under here asks, and whether anything waits. Each element is looked at
    once, however deep: the plan is a stranger's."""
    level = [(_Placed(element, _kind(element), None), under) for element, under in _runs(tree)]
    paused = paused or any(item.kind.endswith("Timer") for item, _ in level)
    asks = waits = False
    for item, under in level:
        below = (False, False)
        if under is not None:
            below = _counting(under, counting, paused=paused)
        if (
            item.kind == "TransactionController"
            # JMeter counts them unless it is told not to.
            and props_of(item.element).get("TransactionController.includeTimers") != "false"
            and ((paused and below[0]) or below[1])
        ):
            counting.append(item.name)
        asks = asks or below[0] or item.kind in HTTP_SAMPLERS or item.kind.endswith("Sampler")
        waits = waits or below[1] or item.kind.endswith("Timer") or _pauses(item)
    return asks, waits


def _measured(root: Element) -> Iterator[Advice]:
    counting: list[str] = []
    # The whole plan is one tree, with no element before it.
    for body in root.findall("hashTree"):
        _counting(body, counting)
    if counting:
        yield Advice(
            code="PAUSE_COUNTED",
            message=f"{_names(counting)} {_verb(counting, 'counts', 'count')} the users' pauses as "
            "time they waited for an answer, so the service looks slower than it is. JMeter does "
            'this unless told not to. Untick "Include duration of timer" in the Transaction '
            "Controller.",
        )


def _labels(found: list[_Placed], runtime: Collection[str]) -> Iterator[Advice]:
    varying = []
    asked: defaultdict[str, set[tuple[str, ...]]] = defaultdict(set)
    for item in found:
        label = name_of(item.element)
        http = item.kind in HTTP_SAMPLERS
        if (http or item.kind == "TransactionController" or item.kind.endswith("Sampler")) and (
            FUNCTION.search(label) or set(VARIABLE.findall(label)) & set(runtime)
        ):
            varying.append(label)
        elif http:
            props = props_of(item.element)
            asked[label].add(
                tuple(props.get(f"HTTPSampler.{part}", "") for part in ("method", "domain", "path"))
            )
    if varying:
        yield Advice(
            code="NAME_VARIES",
            message=f"The name of {_names(varying)} changes from one request to the next, so each "
            "is a transaction of its own with a sample or two, and no percentile means anything. "
            "Give it a fixed name.",
        )
    if shared := [label for label, places in asked.items() if len(places) > 1]:
        yield Advice(
            code="NAME_SHARED",
            message=f"Different requests are called {_names(shared)}, and are reported as one. A "
            "fast one hides a slow one. Give each its own name.",
        )


def _requests(found: list[_Placed]) -> Iterator[Advice]:
    requests = [item for item in found if item.kind in HTTP_SAMPLERS]
    if not requests:
        return
    if not any(item.kind.endswith("Assertion") for item in found):
        yield Advice(
            code="NO_ASSERTION",
            message="Nothing looks at the answers. An error page that arrives with status 200 "
            "counts as a success, and often a fast one. Add a Response Assertion for something "
            "only the right answer has.",
        )

    # A Sample Timeout ends whatever is in its scope, which is near enough to say nothing.
    if any(item.kind == "SampleTimeout" for item in found):
        return
    if any(_gives_up(item) for item in found if item.kind == "ConfigTestElement"):
        return
    if waiting := [item.name for item in requests if not _gives_up(item)]:
        yield Advice(
            code="NO_TIMEOUT",
            message=f"{_names(waiting)} {_verb(waiting, 'waits', 'wait')} for an answer for ever. "
            "A request that never gets one is in no result, and its user asks for nothing more. "
            "A run in which that is still so at the end fails, whatever its limits say. "
            "Set a response timeout, once, in HTTP Request Defaults.",
        )


def _gives_up(item: _Placed) -> bool:
    return props_of(item.element).get("HTTPSampler.response_timeout", "") not in {"", "0"}


def advise(root: Element, runtime: Collection[str]) -> list[Advice]:
    """`runtime` has the names whose value changes while the plan runs."""
    found = list(_placed(root))
    return [
        *_files(found),
        *_groups(found),
        *_measured(root),
        *_labels(found, runtime),
        *_requests(found),
    ]
