"""Merging a run's windows without holding them.

Eight hours of fifty transactions are 288,000 windows. They are read one name after
another, each is unpacked once, and what is kept are the merged sketches: a run ten times
as long takes ten times as long to judge and no more memory.

A sketch is large when it is unpacked, some 200 kB, and small when it is packed. So the
names are finished one at a time, and only what is of all requests together stays open.
"""

from __future__ import annotations

import base64
import math
from bisect import bisect_right
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from itertools import pairwise
from typing import Any

from hdrh.histogram import HdrHistogram

from plimsoll_api.services.comparison import OVERALL, STRETCHES, Stretch
from plimsoll_contracts.metrics import (
    WINDOW_SECONDS,
    from_bytes,
    new_sketch,
    percentile,
    to_bytes,
)
from plimsoll_contracts.results import TransactionSummary


class Merged:
    def __init__(self) -> None:
        self.sketch: HdrHistogram = new_sketch()
        self.count = self.errors = self.total = self.maximum = 0
        self.minimum: int | None = None
        self.began: float | None = None
        self.ended: float | None = None

    def _with(self, low: int | None, began: float | None, ended: float | None) -> None:
        if low is not None:
            self.minimum = low if self.minimum is None else min(self.minimum, low)
        if began is not None:
            self.began = began if self.began is None else min(self.began, began)
        if ended is not None:
            self.ended = ended if self.ended is None else max(self.ended, ended)

    def add(self, row: Any) -> None:
        tags = row.tags or {}
        self.sketch.add(from_bytes(row.sketch))
        self.count += int(tags.get("count", 0))
        self.errors += int(tags.get("errorCount", 0))
        self.total += int(tags.get("total", 0))
        self.maximum = max(self.maximum, int(tags.get("max", 0)))
        # A window from a generator older than these is known to its five seconds.
        start = row.time.timestamp()
        self._with(
            int(tags.get("min", 0)),
            tags.get("began") or start,
            tags.get("ended") or start + WINDOW_SECONDS,
        )

    def merge(self, other: Merged) -> None:
        self.sketch.add(other.sketch)
        self.count += other.count
        self.errors += other.errors
        self.total += other.total
        self.maximum = max(self.maximum, other.maximum)
        self._with(other.minimum, other.began, other.ended)

    @property
    def empty(self) -> bool:
        return self.began is None

    def span(self) -> float:
        """From the first request to the end of the last, quiet times between
        included: counting only the busy ones would credit a target with the
        throughput of the moments it was answering."""
        if self.began is None or self.ended is None:
            return 1.0
        return max(self.ended - self.began, 1.0)

    def summary(self, name: str, *, controller: bool = False) -> TransactionSummary:
        """All but its throughput, which needs to know how long the whole run was."""
        return TransactionSummary(
            transaction=name,
            count=self.count,
            error_count=self.errors,
            error_rate=round(self.errors / self.count, 6) if self.count else 0.0,
            min=self.minimum or 0,
            max=self.maximum,
            mean=round(self.total / self.count, 2) if self.count else 0.0,
            p50=percentile(self.sketch, 50, slowest=self.maximum),
            p90=percentile(self.sketch, 90, slowest=self.maximum),
            p95=percentile(self.sketch, 95, slowest=self.maximum),
            p99=percentile(self.sketch, 99, slowest=self.maximum),
            throughput=0.0,
            controller=controller,
        )

    def packed(self) -> list[Any]:
        return [
            self.count,
            self.errors,
            self.total,
            self.minimum,
            self.maximum,
            self.began,
            self.ended,
            base64.b64encode(to_bytes(self.sketch)).decode("ascii"),
        ]

    @classmethod
    def unpacked(cls, kept: Sequence[Any]) -> Merged:
        merged = cls()
        *numbers, sketch = kept
        merged.count, merged.errors, merged.total, merged.minimum = numbers[:4]
        merged.maximum, merged.began, merged.ended = numbers[4:]
        merged.sketch.add(from_bytes(base64.b64decode(sketch)))
        return merged


class _Cut:
    """A stretch of time in pieces with as many windows each, or as near as it goes."""

    def __init__(self, times: Collection[datetime]) -> None:
        ordered = sorted(times)
        pieces = min(STRETCHES, len(ordered))
        ends = [len(ordered) * piece // pieces for piece in range(pieces + 1)] if pieces else []
        self.starts = [ordered[at] for at in ends[:-1]]
        self.sizes = [end - start for start, end in pairwise(ends)]
        self.pieces = [Merged() for _ in self.starts]

    def merge(self, at: datetime, merged: Merged) -> None:
        if self.pieces:
            self.pieces[max(bisect_right(self.starts, at) - 1, 0)].merge(merged)

    def stretches(self) -> list[Stretch]:
        return [
            Stretch(
                percentile(piece.sketch, 95),
                piece.errors / piece.count,
                piece.count / size,
            )
            for piece, size in zip(self.pieces, self.sizes, strict=True)
            if piece.count
        ]


class Folded:
    """One part of a run: the whole of it, or that in which all users were there."""

    def __init__(self, times: Collection[datetime] = ()) -> None:
        self.overall = Merged()
        self.cut = _Cut(times)
        self.summaries: list[TransactionSummary] = []
        self.stretches: dict[str, list[Stretch]] = {}

    def transactions(self) -> list[TransactionSummary]:
        # One span for all of them. Over its own, a request made once in an hour would
        # look like one every few seconds.
        span = self.overall.span()
        return [
            item.model_copy(update={"throughput": round(item.count / span, 3)})
            for item in sorted(self.summaries, key=lambda item: item.transaction)
        ]

    def summary(self, name: str) -> TransactionSummary:
        throughput = round(self.overall.count / self.overall.span(), 3)
        return self.overall.summary(name).model_copy(update={"throughput": throughput})

    def all_stretches(self) -> dict[str, list[Stretch]]:
        return {OVERALL: self.cut.stretches(), **self.stretches}


class Fold:
    """The rows of a run, all of one name together and in order of time.

    `groups` are the names of what is timed as a group. Their requests have rows of their
    own, so counting both counts them twice. When a plan reports nothing but groups, they
    are all there is.
    """

    def __init__(
        self,
        *,
        steady_at: float | None,
        times: Collection[datetime],
        groups: Collection[str],
        only_groups: bool,
    ) -> None:
        self._steady_at = steady_at
        self._groups = set(groups)
        self._only_groups = only_groups
        self.whole = Folded(times)
        self.steady = Folded([at for at in times if self._is_steady(at)])
        # When its first request began, whatever it was of.
        self.began: float | None = None
        self._name: str | None = None
        self._rows: list[Any] = []

    def _is_steady(self, at: datetime) -> bool:
        return self._steady_at is not None and at.timestamp() >= self._steady_at

    def add(self, rows: Iterable[Any]) -> None:
        for row in rows:
            if row.entity_id != self._name:
                self._finish()
                self._name = row.entity_id
            self._rows.append(row)

    def close(self) -> Fold:
        self._finish()
        return self

    def _finish(self) -> None:
        rows, name = self._rows, self._name
        self._rows = []
        if name is None or not rows:
            return
        times = {row.time for row in rows}
        parts = [(self.whole, _Cut(times), Merged())]
        if steady := {at for at in times if self._is_steady(at)}:
            parts.append((self.steady, _Cut(steady), Merged()))
        # Between two of these a window belongs to the same piece of everything, so it is
        # unpacked and added once.
        marks = sorted({at for part, cut, _ in parts for at in (*part.cut.starts, *cut.starts)})
        counts = self._only_groups or name not in self._groups

        def pass_on(at: datetime, piece: Merged) -> None:
            for part, cut, merged in parts:
                if part is self.steady and not self._is_steady(at):
                    continue
                merged.merge(piece)
                cut.merge(at, piece)
                if counts:
                    part.overall.merge(piece)
                    part.cut.merge(at, piece)

        piece, since, following = Merged(), rows[0].time, bisect_right(marks, rows[0].time)
        for row in rows:
            if following < len(marks) and row.time >= marks[following]:
                pass_on(since, piece)
                piece, since = Merged(), row.time
                following = bisect_right(marks, row.time)
            piece.add(row)
        pass_on(since, piece)

        for part, cut, merged in parts:
            part.summaries.append(merged.summary(name, controller=name in self._groups))
            part.stretches[name] = cut.stretches()
        began = parts[0][2].began
        if began is not None:
            self.began = began if self.began is None else min(self.began, began)


class Running:
    """What a run that goes on has measured so far, kept from one look to the next.

    Without it each look at the seventh hour of a run would merge seven hours.
    """

    VERSION = 1

    def __init__(self, steady_at: float | None, kept: dict[str, Any] | None = None) -> None:
        self.steady_at = steady_at
        usable = (
            kept is not None
            and kept.get("version") == self.VERSION
            # A generator that began after the others moves the end of the climb.
            and kept.get("steadyAt") == steady_at
        )
        # Up to here every window is in it, and none from here on.
        self.through: float | None = kept["through"] if kept and usable else None
        self._before: dict[str, Any] = dict(kept["names"]) if kept and usable else {}
        self._after: dict[str, Any] = {}
        self._parts: dict[bool, list[tuple[TransactionSummary, bool]]] = {False: [], True: []}
        # Of requests, and of groups, for the plan that has nothing else.
        self._overall = {(steady, group): Merged() for steady in (0, 1) for group in (0, 1)}
        self.began: float | None = None
        self._name: str | None = None
        self._rows: list[Any] = []

    def add(self, rows: Iterable[Any], until: float) -> None:
        """New windows, all of one name together. Those from `until` on are shown and not
        kept: more may come for them."""
        for row in rows:
            if row.entity_id != self._name:
                self._finish(until)
                self._name = row.entity_id
            self._rows.append(row)

    def _finish(self, until: float) -> None:
        rows, self._rows = self._rows, []
        if self._name is not None and rows:
            self._look_at(self._name, rows, until)

    def _look_at(self, name: str, rows: list[Any], until: float) -> None:
        group, *packed = self._before.pop(name, [False, None, None])
        group = group or any((row.tags or {}).get("controller") for row in rows)
        parts = [Merged.unpacked(item) if item else Merged() for item in packed]

        def add(some: list[Any]) -> None:
            begins = math.inf if self.steady_at is None else self.steady_at
            both = Merged()
            for row in some:
                (parts[0] if row.time.timestamp() < begins else both).add(row)
            if not both.empty:
                parts[0].merge(both)
                parts[1].merge(both)

        add([row for row in rows if row.time.timestamp() < until])
        if not parts[0].empty:
            self._after[name] = [group, *(None if p.empty else p.packed() for p in parts)]
        add([row for row in rows if row.time.timestamp() >= until])
        for steady, merged in enumerate(parts):
            if not merged.empty:
                summary = merged.summary(name, controller=group)
                self._parts[bool(steady)].append((summary, group))
                self._overall[steady, int(group)].merge(merged)
        if (began := parts[0].began) is not None:
            self.began = began if self.began is None else min(self.began, began)

    def close(self, until: float) -> Running:
        self._finish(until)
        for name in list(self._before):
            self._look_at(name, [], until)
        self.through = until
        return self

    def part(self, *, steady: bool) -> Folded:
        folded = Folded()
        folded.summaries = [summary for summary, _ in self._parts[steady]]
        only_groups = self._overall[0, 0].empty
        folded.overall = self._overall[int(steady), int(only_groups)]
        return folded

    def kept(self) -> dict[str, Any]:
        return {
            "version": self.VERSION,
            "through": self.through,
            "steadyAt": self.steady_at,
            "names": self._after,
        }
