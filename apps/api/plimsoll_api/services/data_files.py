"""Whether the data files of a plan can be shared out as its manifest asks."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from plimsoll_api.plans.jmx import PlanSummary
from plimsoll_api.plans.manifest import (
    ManifestData,
    ManifestError,
    entry_for,
    find_manifest,
    parse_manifest,
)
from plimsoll_contracts.data import DataProblem, Distribution, SharedOut, check, normal


@dataclass(frozen=True)
class DataRead:
    """What a run pins of it, and what somebody should know."""

    shared_out: list[SharedOut] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _refusals(wanted: SharedOut, summary: PlanSummary) -> list[str]:
    """What the plan does that would make a promise of it a lie."""
    refused = []
    if normal(wanted.path) in {normal(name) for name in summary.read_by_functions}:
        refused.append("a function in the plan also reads it, and would not keep to the shares")
    if wanted.distribution is Distribution.UNIQUE and not summary.numbered_users:
        refused.append("only the users of an ordinary Thread Group can each be given their own")
    return refused


def problems(
    data: ManifestData,
    summary: PlanSummary,
    directory: Path,
    root: Path,
    *,
    users: int | None = None,
    generators: int | None = None,
) -> list[str]:
    if data.distribution is Distribution.SHARED:
        return []
    wanted = SharedOut(path=data.path, distribution=data.distribution)
    found = _refusals(wanted, summary)
    try:
        check(wanted, summary.data_sets, directory, root, users=users, generators=generators)
    except DataProblem as exc:
        found.append(str(exc))
    return [f"{data.path} is to be {data.distribution}, but {problem}." for problem in found]


def runs_out(summary: PlanSummary, apart: set[str]) -> list[str]:
    """Said and not refused: plans have done it for years, and some mean it."""
    return [
        f'{item.filename}: after its last row the plan goes on with "<EOF>" for every value, '
        "because neither recycling nor stopping is ticked."
        for item in summary.data_sets
        if item.runs_out and normal(item.filename) not in apart
    ]


def read(
    root: Path, plan_path: str, summary: PlanSummary, *, users: int, generators: int
) -> DataRead:
    """Read again at every start, and not only when the repository was connected: a run
    is of a commit, and this may be another one."""
    file = find_manifest(root, plan_path)
    entry = None
    if file is not None:
        try:
            entry = entry_for(parse_manifest(file.read_text(errors="replace")), plan_path)
        except ManifestError as exc:
            return DataRead(problems=[f"The manifest cannot be read, and may ask for more: {exc}"])

    directory = (root / plan_path).parent
    shared_out, said, wrong = [], [], []
    for data in entry.data if entry else []:
        if not (directory / data.path).is_file():
            wrong.append(f"{data.path} is declared in the manifest but absent at this commit.")
            continue
        found = problems(data, summary, directory, root, users=users, generators=generators)
        wrong.extend(found)
        if not found and data.distribution is not Distribution.SHARED:
            shared_out.append(SharedOut(path=data.path, distribution=data.distribution))
            whose = "user" if data.distribution is Distribution.UNIQUE else "generator"
            said.append(f"{data.path}: each {whose} has rows of its own.")
    apart = {normal(item.path) for item in shared_out}
    whole = [name for name in summary.data_files if normal(name) not in apart]
    if whole and generators > 1:
        said.append(
            f"{', '.join(whole)}: each of the {generators} generators has all of it, so the "
            "same rows are sent from each."
        )
    said.extend(runs_out(summary, apart))
    return DataRead(shared_out=shared_out, said=said, problems=wrong)
