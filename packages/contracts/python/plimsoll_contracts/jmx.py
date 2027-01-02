"""Reading a JMeter plan, once, for everyone who has to.

The control plane reads a plan to decide whether it may run, and the agent
reads it again immediately before traffic. Those two gates are only worth
having if they agree on what a plan says, so they share this file.

A .jmx is executable configuration supplied by a user: untrusted input.

defusedxml refuses external entities and the billion-laughs expansion, both of
which the stock parser resolves happily inside the API container.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import ParseError, fromstring

from plimsoll_contracts.data import DataSet
from plimsoll_contracts.elements import (
    CONTAINED,
    HTTP_SAMPLERS,
    SCRIPT_FUNCTION,
    SERVER_PROPS,
    why_refused,
)
from plimsoll_contracts.lint import Advice, advise
from plimsoll_contracts.tree import class_of, name_of, not_as_saved, props_of

MAX_PLAN_BYTES = 5 * 1_048_576

# ${NAME}, excluding ${__function(...)} which JMeter resolves itself.
VARIABLE = re.compile(r"\$\{(?!__)([A-Za-z_][A-Za-z0-9_]*)\}")
# ${__P(name)}, ${__P(name,default)}: how a plan reads a property, which is how
# the agent hands it a stored value and the workload.
PROPERTY = re.compile(r"\$\{__(?:P|property)\(\s*([^,(){}\s]+)\s*(?:,([^(){}]*))?\)\}")
WORKLOAD_PROPERTIES = {"threads", "rampup", "duration", "schedule"}
FILE_FUNCTION = re.compile(r"\$\{__(?:CSVRead|StringFromFile|FileToString)\(\s*([^,(){}]+)")
# A function may store its result: ${__Random(1,9,ORDER_ID)} defines ORDER_ID.
FUNCTION_ARGUMENT = re.compile(r"[,(]\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)")
# A property is for the whole engine, and a plan may set one while it runs.
SET_PROPERTY = re.compile(r"\$\{__setProperty\(\s*([^,]*?)\s*,")
SCRIPT_PROPERTY = re.compile(r"props\.(?:put|setProperty)\(\s*[\"']([^\"',$]+)[\"']\s*,")
SCRIPT_ASSIGNMENT = re.compile(r"vars\.put(?:Object)?\(\s*[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']")
# An extractor named TOKEN also publishes TOKEN_1, TOKEN_g0 and TOKEN_matchNr.
EXTRACTED_SUFFIX = re.compile(r"_(?:\d+|matchNr|g\d*|\d+_g\d*)$")

DOMAIN_PROP = "HTTPSampler.domain"
PORT_PROP = "HTTPSampler.port"
PROTOCOL_PROP = "HTTPSampler.protocol"
PATH_PROP = "HTTPSampler.path"
PROXY_PROP = "HTTPSampler.proxyHost"

# Properties in which an element names a variable it will set.
DEFINING_PROPS = {
    "RegexExtractor.refname",
    "BoundaryExtractor.refname",
    "HtmlExtractor.refname",
    "XPathExtractor.refname",
    "XPathExtractor2.refname",
    "JSONPostProcessor.referenceNames",
    "JMESExtractor.referenceName",
    # Of a database, where `NAME` gives NAME_1, NAME_2 and so on, and of a procedure itself.
    "resultVariable",
    "CounterConfig.name",
    "ForeachController.returnVal",
    "variableName",
}


class PlanParseError(Exception):
    """The document is not well-formed, or resolves entities we refuse."""


@dataclass(frozen=True)
class PlanTarget:
    scheme: str
    host: str
    port: int | None


@dataclass(frozen=True)
class RiskyElement:
    name: str
    testclass: str
    reason: str


@dataclass(frozen=True)
class PlanSummary:
    thread_groups: list[str] = field(default_factory=list)
    # Those that only prepare or clean up. Their users are none of the load.
    aside_groups: list[str] = field(default_factory=list)
    transaction_controllers: list[str] = field(default_factory=list)
    # What the requests themselves are called.
    requests: list[str] = field(default_factory=list)
    timers: list[str] = field(default_factory=list)
    # Names the plan expects from outside: referenced, and defined nowhere in it.
    variables: list[str] = field(default_factory=list)
    data_files: list[str] = field(default_factory=list)
    targets: list[PlanTarget] = field(default_factory=list)
    # User Defined Variables, which a target host may be written in terms of.
    defined: dict[str, str] = field(default_factory=dict)
    # Goes somewhere the plan does not say. The run's network limits decide.
    risky: list[RiskyElement] = field(default_factory=list)
    # Refused unless an administrator has permitted that element by name.
    refused: list[RiskyElement] = field(default_factory=list)
    # Names whose value only the run knows: a CSV column, an extracted token.
    # Whatever is stored under the same name is not what the plan will use.
    runtime: frozenset[str] = frozenset()
    # Properties that the plan sets while it runs. None when it does not say which.
    runtime_properties: frozenset[str] | None = frozenset()
    # Referenced as ${NAME} and defined nowhere, so the agent has to define it.
    undefined: list[str] = field(default_factory=list)
    # Reasons this plan would not generate the load it is asked for.
    workload_problems: list[str] = field(default_factory=list)
    reads_duration: bool = False
    data_sets: list[DataSet] = field(default_factory=list)
    # Files that a function reads by itself, past any CSV Data Set.
    read_by_functions: list[str] = field(default_factory=list)
    # Whether its users are numbered from one to as many as were asked for. Those of a
    # thread group that starts new ones as it goes are not.
    numbered_users: bool = True
    # Whether it starts users at a rate it is given, or runs as many as it is given.
    takes_schedule: bool = False
    # What makes it measure something else than it seems to. It may run all the same.
    advice: list[Advice] = field(default_factory=list)


def _port(value: str) -> int | None:
    return int(value) if re.fullmatch(r"[0-9]{1,5}", value) else None


def _enabled(tree: Element) -> Iterator[Element]:
    """Test elements JMeter would run.

    A .jmx pairs each element with the hashTree that follows it, so disabling
    an element removes that whole subtree -- and only an exact "false" does.
    """
    skip = False
    for child in tree:
        if child.tag == "hashTree":
            if not skip:
                yield from _enabled(child)
            skip = False
        else:
            skip = child.get("enabled") == "false"
            if not skip:
                yield child


def _pointed_at(root: Element) -> set[str] | None:
    """The names of what the plan's Module Controllers run. None when one does not say it
    in a way that can be read, and it may be anything then."""
    names: set[str] = set()
    for controller in root.iter():
        if class_of(controller) != "ModuleController":
            continue
        paths = [prop for prop in controller if prop.get("name") == "ModuleController.node_path"]
        if not paths or any(
            # Of a number JMeter takes the value, and "05" is the part called 5.
            len(path) == 0 or any(part.tag != "stringProp" or len(part) for part in path)
            for path in paths
        ):
            return None
        names.update((path[-1].text or "").strip() for path in paths)
    return names


def _brought_in(root: Element) -> Iterator[Element]:
    """What is off where it stands, and that a Module Controller runs all the same.

    JMeter finds it by its name, whatever is off around it, and switches that one on. What
    is off inside it stays off. Every element of that name is taken here, since which one
    JMeter takes depends on the whole path.
    """
    names = _pointed_at(root)
    if names is not None and not names:
        return
    given = {id(element) for element in _enabled(root)}
    for tree in root.iter("hashTree"):
        parts = list(tree)
        for position, child in enumerate(parts):
            if child.tag == "hashTree" or not (names is None or name_of(child) in names):
                continue
            below = parts[position + 1 : position + 2]
            inside = _enabled(below[0]) if below and below[0].tag == "hashTree" else ()
            for element in (child, *inside):
                if id(element) not in given:
                    given.add(id(element))
                    yield element


def _set_by_the_plan(said: str) -> frozenset[str] | None:
    """A script may make the name up, as it may open a connection of its own: it is shown as
    what goes somewhere the plan does not say, and the network's limits hold it."""
    found = {name.strip() for name in SET_PROPERTY.findall(said)}
    if any("${" in name for name in found):
        return None
    return frozenset(found | set(SCRIPT_PROPERTY.findall(said)))


def _begins_a_url(text: str) -> bool:
    return "http://".startswith(text) or "https://".startswith(text)


def _http_targets(props: dict[str, str], defaults: dict[str, str]) -> Iterator[PlanTarget]:
    scheme = props.get(PROTOCOL_PROP) or defaults.get(PROTOCOL_PROP) or "http"
    port = _port(props.get(PORT_PROP) or defaults.get(PORT_PROP) or "")
    path = props.get(PATH_PROP, "")
    if path.lower().startswith(("http://", "https://")):
        # JMeter lets an absolute URL in the path replace the host entirely.
        authority = path.split("://", 1)[1]
        host = re.split(r"[/?#\\]", authority, maxsplit=1)[0].rpartition("@")[2]
        name, separator, number = host.rpartition(":")
        if separator and re.fullmatch(r"[0-9]{1,5}", number):
            yield PlanTarget(path.split("://", 1)[0].lower(), name, int(number))
        else:
            yield PlanTarget(path.split("://", 1)[0].lower(), host, None)
    elif "${" in path and _begins_a_url(path.split("${", 1)[0].lower()):
        # Could expand to such a URL: "${path}", and "http${rest}" too. "/${path}" cannot,
        # and says so.
        yield PlanTarget(scheme, path, None)
    if props.get(DOMAIN_PROP):
        yield PlanTarget(scheme, props[DOMAIN_PROP], port)
    if props.get(PROXY_PROP):
        yield PlanTarget("http", props[PROXY_PROP], _port(props.get("HTTPSampler.proxyPort", "")))


def _arguments(element: Element) -> dict[str, str]:
    found: dict[str, str] = {}
    for argument in element.iter("elementProp"):
        # Of whichever type: one for a request defines a variable just as well.
        props = props_of(argument)
        if props.get("Argument.name"):
            found[props["Argument.name"]] = props.get("Argument.value", "")
    return found


def _data_set(props: dict[str, str]) -> DataSet:
    names = props.get("variableNames", "")
    return DataSet(
        filename=props["filename"],
        names=tuple(part.strip() for part in names.split(",")) if names else (),
        ignores_first_line=props.get("ignoreFirstLine") == "true",
        quoted=props.get("quotedData") == "true",
        delimiter=props.get("delimiter", ","),
        encoding=props.get("fileEncoding", ""),
        share_mode=props.get("shareMode", ""),
        recycles=props.get("recycle") == "true",
        stops=props.get("stopThread") == "true",
    )


def _workload_problems(groups: list[tuple[str, bool]]) -> list[str]:
    """JMeter takes the number of users from the plan. A plan that does not ask
    for ours runs its own number, and the results describe a test nobody asked
    for -- so this is a refusal, not a hint."""
    if not groups:
        return ["The plan has no enabled thread group, so it would generate no load."]
    problems = [
        f"Thread group {name!r} does not read ${{__P(threads)}}, so it would ignore the "
        "number of virtual users asked for. An Open Model Thread Group can read "
        "${__P(schedule)} instead, for a test that asks for a rate."
        for name, wired in groups
        if not wired
    ]
    wired_groups = [name for name, wired in groups if wired]
    if len(wired_groups) > 1:
        problems.append(
            f"{len(wired_groups)} thread groups each read the workload and would each start "
            "all of it: " + ", ".join(repr(name) for name in wired_groups) + "."
        )
    return problems


def parse_plan(text: str, *, read_header: Callable[[str], list[str]] | None = None) -> PlanSummary:
    """`read_header` returns the first row of a data file, for a CSV Data Set
    that takes its variable names from there rather than declaring them."""
    try:
        root = fromstring(text)
    except (ParseError, ValueError, RecursionError) as exc:
        raise PlanParseError(str(exc)) from exc

    if root.tag != "jmeterTestPlan":
        raise PlanParseError("This is XML, but not a JMeter test plan.")
    if (difference := not_as_saved(root)) is not None:
        raise PlanParseError(
            f"This plan is not written as JMeter writes one: {difference}. What it does could "
            "be something else than what is checked. Open it in JMeter and save it again."
        )

    thread_groups: set[str] = set()
    aside_groups: set[str] = set()
    main_groups: list[tuple[str, bool]] = []
    controllers: set[str] = set()
    requests: set[str] = set()
    timers: set[str] = set()
    data_files: set[str] = set()
    data_sets: list[DataSet] = []
    numbered_users = True
    takes_schedule = False
    targets: set[PlanTarget] = set()
    defined: dict[str, str] = {}
    redefined: set[str] = set()
    # JMeter saves a quote in a script as &quot;.
    said = unescape(text)
    names: set[str] = set(FUNCTION_ARGUMENT.findall(text)) | set(SCRIPT_ASSIGNMENT.findall(said))
    risky: set[RiskyElement] = set()
    refused: set[RiskyElement] = set()

    brought_in = list(_brought_in(root))
    elsewhere = {id(element) for element in brought_in}
    # Those first, so that of two defaults the one that is on is shown.
    elements = brought_in + list(_enabled(root))
    # Which defaults apply to a sampler is a matter of scope. The port shown is
    # the last one's; the hosts are all checked, whichever apply.
    defaults: dict[str, str] = {}
    for element in elements:
        if class_of(element) == "ConfigTestElement":
            defaults |= {name: value for name, value in props_of(element).items() if value}

    for element in elements:
        testclass = class_of(element)
        props = props_of(element)
        for prop in DEFINING_PROPS & props.keys():
            names.update(part.strip() for part in re.split("[;,]", props[prop]) if part.strip())

        if testclass.endswith("ThreadGroup") and id(element) in elsewhere:
            # What is in it runs, and it starts no users of its own.
            pass
        elif testclass.endswith("ThreadGroup"):
            thread_groups.add(name_of(element))
            if testclass not in {"SetupThreadGroup", "PostThreadGroup"}:
                texts = " ".join(part.text or "" for part in element.iter())
                read = {match[0] for match in PROPERTY.findall(texts)}
                scheduled = testclass == "OpenModelThreadGroup" and "schedule" in read
                takes_schedule = takes_schedule or scheduled
                main_groups.append((name_of(element) or "unnamed", scheduled or "threads" in read))
                numbered_users = numbered_users and testclass == "ThreadGroup"
            else:
                aside_groups.add(name_of(element))
        elif testclass == "TransactionController":
            controllers.add(name_of(element))
        elif testclass.endswith("Timer"):
            timers.add(name_of(element))
        elif testclass == "CSVDataSet":
            filename = props.get("filename", "")
            if filename:
                data_files.add(filename)
                data_sets.append(_data_set(props))
            if props.get("variableNames"):
                names.update(part.strip() for part in props["variableNames"].split(","))
            elif filename and read_header is not None:
                names.update(read_header(filename))
        elif testclass.startswith("JDBC") and props.get("variableNames"):
            names.update(part.strip() for part in props["variableNames"].split(","))
        elif testclass in {"TestPlan", "Arguments"}:
            for name, value in _arguments(element).items():
                if defined.setdefault(name, value) != value:
                    # Two values for one name: which wins is JMeter's to say.
                    redefined.add(name)
        elif testclass == "UserParameters":
            for collection in element.iter("collectionProp"):
                if collection.get("name") == "UserParameters.names":
                    names.update((prop.text or "").strip() for prop in collection)
        elif testclass == "ConfigTestElement" or testclass in HTTP_SAMPLERS:
            # Defaults count as targets in their own right, so a sampler that
            # names no host is covered by whichever of them applies to it.
            targets.update(_http_targets(props, defaults))
            targets.update(
                PlanTarget(scheme, props[prop], None)
                for scheme, prop in SERVER_PROPS.values()
                if testclass == "ConfigTestElement" and props.get(prop)
            )
        elif testclass == "DNSCacheManager":
            # "This name is at that address", which is then where requests go.
            for entry in element.iter("elementProp"):
                address = props_of(entry).get("StaticHost.Address")
                if address:
                    targets.update(
                        PlanTarget("dns", part.strip(), None)
                        for part in address.split(",")
                        if part.strip()
                    )
        elif testclass in SERVER_PROPS:
            scheme, prop = SERVER_PROPS[testclass]
            if props.get(prop):
                targets.add(PlanTarget(scheme, props[prop], None))

        if testclass in HTTP_SAMPLERS or testclass.endswith("Sampler"):
            requests.add(name_of(element))

        if testclass in CONTAINED:
            risky.add(RiskyElement(name_of(element), testclass, CONTAINED[testclass]))
        if reason := why_refused(testclass):
            refused.add(RiskyElement(name_of(element), testclass, reason))

    for function in set(SCRIPT_FUNCTION.findall(text)):
        risky.add(RiskyElement(f"__{function}", "function", "runs a script"))

    known = names | defined.keys()
    properties = {name: default for name, default in PROPERTY.findall(text)}
    # Collected from the document text rather than per element: a reference can
    # hide in an attribute, a header value, a path, or a body, and enumerating
    # the places it may appear is how one gets missed.
    undefined = {
        name
        for name in VARIABLE.findall(text)
        if name not in known and EXTRACTED_SUFFIX.sub("", name) not in names
    }
    # A property with no default has to come from somewhere too.
    required = {
        name
        for name, default in properties.items()
        if not default.strip() and name not in WORKLOAD_PROPERTIES
    }
    return PlanSummary(
        thread_groups=sorted(filter(None, thread_groups)),
        # One that shares its name with a group of the load cannot be told from it.
        aside_groups=sorted(aside_groups - {name for name, _ in main_groups}),
        transaction_controllers=sorted(filter(None, controllers)),
        requests=sorted(filter(None, requests)),
        timers=sorted(filter(None, timers)),
        variables=sorted(undefined | required),
        data_files=sorted(data_files),
        targets=sorted(targets, key=lambda t: (t.host, t.port or 0, t.scheme)),
        defined=defined,
        risky=sorted(risky, key=lambda r: (r.testclass, r.name)),
        refused=sorted(refused, key=lambda r: (r.testclass, r.name)),
        runtime=frozenset(names | redefined),
        runtime_properties=_set_by_the_plan(said),
        undefined=sorted(undefined),
        workload_problems=_workload_problems(main_groups),
        # A schedule says how long, too.
        reads_duration="duration" in properties or takes_schedule,
        data_sets=data_sets,
        read_by_functions=sorted({name.strip() for name in FILE_FUNCTION.findall(text)}),
        numbered_users=numbered_users,
        takes_schedule=takes_schedule,
        # A variable of the plan has one value for the whole run, whoever else names it.
        advice=advise(root, names - defined.keys()),
    )


def parse_plan_file(plan_file: Path, root: Path) -> PlanSummary:
    """Parse a plan in its checkout, reading CSV headers that sit beside it."""

    def read_header(filename: str) -> list[str]:
        candidate = (plan_file.parent / filename).resolve()
        if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
            return []
        with candidate.open(errors="replace") as handle:
            return [part.strip().strip('"') for part in handle.readline(8192).split(",")]

    return parse_plan(read_plan(plan_file, root), read_header=read_header)


def read_plan(plan_file: Path, root: Path) -> str:
    """The repository is a stranger's: its files may be links out of it, or
    large enough to exhaust the process that reads them."""
    resolved = plan_file.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise PlanParseError("The plan is a link to somewhere outside the repository.")
    if resolved.stat().st_size > MAX_PLAN_BYTES:
        raise PlanParseError(f"The plan is larger than {MAX_PLAN_BYTES // 1_048_576} MiB.")
    return resolved.read_text(errors="replace")
