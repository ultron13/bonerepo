"""Who gets which row of a data file.

A file that every generator has whole is replayed by every generator: the same accounts
signing in from three machines at once. So a manifest can say that a file is shared out,
and this is what that means. The control plane reads it to decide whether a run may start,
and the agent to do it, for the same reason that they share the reader of plans.

Rows are counted as JMeter counts them (`FileServer`, `CSVSaveService.csvReadFile`):
whether the first line is names or data, and where a row ends when a value may hold a line
break, are settings of the CSV Data Set that reads the file.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

from pydantic import BaseModel, ConfigDict

# Read into the memory of whoever checks it, and of a generator that needs it for load.
MOST_BYTES = 32 * 1_048_576
# One line of them is enough to find the rest by.
NAMED = 3


class Distribution(StrEnum):
    # Every generator has all of it.
    SHARED = "shared"
    # Every generator has rows of its own, and together they have all of them.
    PARTITIONED = "partitioned"
    # So does every virtual user, for the whole run.
    UNIQUE = "unique"


class SharedOut(BaseModel):
    """One file and how it is shared out, as a run pins it and a generator is told it."""

    model_config = ConfigDict(frozen=True)

    path: str
    distribution: Distribution


class DataProblem(Exception):
    """Why a file cannot be shared out, for whoever wrote the plan."""


@dataclass(frozen=True)
class DataSet:
    """A CSV Data Set of a plan: how it reads its file."""

    filename: str
    names: tuple[str, ...] = ()
    ignores_first_line: bool = False
    quoted: bool = False
    delimiter: str = ","
    encoding: str = ""
    share_mode: str = ""
    recycles: bool = False
    stops: bool = False

    @property
    def runs_out(self) -> bool:
        """After the last row JMeter goes on, with "<EOF>" for every value. A plan that was
        written by hand and says nothing of it does that too."""
        return not self.recycles and not self.stops

    @property
    def first_line_is_names(self) -> bool:
        return self.ignores_first_line or not self.names


@dataclass(frozen=True)
class Share:
    """What one generator is of the whole."""

    ordinal: int
    generators: int
    first_user: int
    users: int
    total_users: int


def normal(path: str) -> str:
    """`./data/users.csv` and `data/users.csv` are one file."""
    return posixpath.normpath(path.strip().replace("\\", "/"))


def _lines(handle: BinaryIO) -> Iterator[bytes]:
    for line in handle:
        # JMeter also ends a line at a carriage return alone.
        yield from re.split(rb"\r\n|\r|\n", line.rstrip(b"\r\n"))


def _rows(handle: BinaryIO, *, quoted: bool) -> Iterator[bytes]:
    if not quoted:
        yield from _lines(handle)
        return
    held: list[bytes] = []
    inside = False
    for line in handle:
        held.append(line)
        inside ^= line.count(b'"') % 2 == 1
        if not inside:
            whole = b"".join(held)
            held = []
            yield whole.rstrip(b"\r\n")
    if held:
        raise DataProblem("a quotation mark in it is never closed")


def rows(file: Path, how: DataSet) -> Iterator[bytes]:
    """The first is the line of names, if there is one. Empty lines are left out: JMeter
    takes one for the end of the file."""
    with file.open("rb") as handle:
        for row in _rows(handle, quoted=how.quoted):
            if row.strip():
                yield row


def reader_of(path: str, data_sets: Sequence[DataSet]) -> DataSet:
    """How the plan reads this file, which has to be one way."""
    found = [item for item in data_sets if normal(item.filename) == normal(path)]
    if not found:
        raise DataProblem(
            "no CSV Data Set of the plan reads it by that name, so sharing it out would "
            "change nothing"
        )
    ways = {(item.first_line_is_names, item.quoted, item.encoding.lower()) for item in found}
    if len(ways) > 1:
        raise DataProblem("the plan reads it in two different ways")
    first = found[0]
    if re.match(r"(utf|ucs)[-_]?(16|32|2|4)", first.encoding, re.I) or "${" in first.encoding:
        raise DataProblem(f"its encoding, {first.encoding}, cannot be shared out; use UTF-8")
    if "${" in first.delimiter:
        raise DataProblem("the plan takes its delimiter from a variable")
    return first


def _within(path: str, directory: Path, root: Path) -> Path:
    file = (directory / normal(path)).resolve()
    if not file.is_relative_to(directory.resolve()) or not file.is_relative_to(root.resolve()):
        raise DataProblem("it is outside the directory of the plan")
    if not file.is_file():
        raise DataProblem("it is not there at this commit")
    if file.stat().st_size > MOST_BYTES:
        raise DataProblem(f"it is larger than {MOST_BYTES // 1_048_576} MiB")
    return file


def check(
    wanted: SharedOut,
    data_sets: Sequence[DataSet],
    directory: Path,
    root: Path,
    *,
    users: int | None = None,
    generators: int | None = None,
) -> int:
    """How many rows it has. Raises `DataProblem` when it cannot be shared out, among so
    many if that is known."""
    how = reader_of(wanted.path, data_sets)
    if any(item.runs_out for item in data_sets if normal(item.filename) == normal(wanted.path)):
        raise DataProblem(
            'after the last row the plan goes on with "<EOF>" for every value. Tick "Recycle '
            'on EOF" or "Stop thread on EOF" in the CSV Data Set'
        )
    if wanted.distribution is Distribution.PARTITIONED:
        for item in data_sets:
            if normal(item.filename) == normal(wanted.path) and (
                item.share_mode in ("shareMode.thread", "Current thread") or "${" in item.share_mode
            ):
                raise DataProblem(
                    "its sharing mode makes every user read from the beginning, so users of "
                    'one generator would have the same rows. Say "unique", or set the sharing '
                    'mode to "All threads"'
                )
    found = rows(_within(wanted.path, directory, root), how)
    if how.first_line_is_names and next(found, None) is None:
        raise DataProblem("it is empty")

    count, seen, twice = 0, dict[int, int](), list[str]()
    for row in found:
        count += 1
        if count == 1 and not how.first_line_is_names and _is_names(row, how):
            raise DataProblem(
                "its first line is the names of its columns, and the plan reads it as data. "
                'Tick "Ignore first line" in the CSV Data Set'
            )
        if wanted.distribution is Distribution.UNIQUE:
            before = seen.setdefault(hash(row), count)
            if before != count and len(twice) < NAMED:
                twice.append(f"{before} and {count}")
    if twice:
        raise DataProblem(f"rows {', '.join(twice)} are the same, so two users would share one")
    if wanted.distribution is Distribution.UNIQUE and users is not None and count < users:
        raise DataProblem(f"it has {count} rows for {users} virtual users")
    if generators is not None and count < generators:
        raise DataProblem(f"it has {count} rows for {generators} generators")
    if not count:
        raise DataProblem("it has no rows")
    return count


def _is_names(row: bytes, how: DataSet) -> bool:
    delimiter = "\t" if how.delimiter == "\\t" else how.delimiter or ","
    found = row.decode("utf-8", errors="replace").lstrip("\ufeff").split(delimiter)
    return tuple(part.strip().strip('"') for part in found) == how.names


def partition(count: int, share: Share) -> range:
    """Rows as users are allocated: the remainder one each to the first generators."""
    base, left = divmod(count, share.generators)
    first = share.ordinal * base + min(share.ordinal, left)
    return range(first, first + base + (share.ordinal < left))


def own_file(path: str, user: int | str) -> str:
    """The file of one user of a generator, counted from one as JMeter does."""
    return f"{normal(path)}.users/{user}.csv"


def share_out(
    wanted: SharedOut, data_sets: Sequence[DataSet], directory: Path, root: Path, share: Share
) -> None:
    """Leave in the plan's directory what this generator is to have, and nothing else."""
    # Again, of the bytes that arrived: the last chance to say no.
    count = check(
        wanted, data_sets, directory, root, users=share.total_users, generators=share.generators
    )
    how = reader_of(wanted.path, data_sets)
    file = _within(wanted.path, directory, root)
    found = rows(file, how)
    head = [next(found)] if how.first_line_is_names else []

    if wanted.distribution is Distribution.PARTITIONED:
        mine = partition(count, share)
        kept = [row for place, row in enumerate(found) if place in mine]
        file.write_bytes(b"\n".join([*head, *kept]) + b"\n")
        return

    # Every row is somebody's: the first ones one each, and round again.
    each: list[list[bytes]] = [[] for _ in range(share.users)]
    for place, row in enumerate(found):
        user = place % share.total_users - share.first_user
        if 0 <= user < share.users:
            each[user].append(row)
    file.with_name(file.name + ".users").mkdir()
    for user, own in enumerate(each, start=1):
        (directory / own_file(wanted.path, user)).write_bytes(b"\n".join([*head, *own]) + b"\n")
    # Whatever else in the plan would read all of it fails, rather than share it quietly.
    file.unlink()
