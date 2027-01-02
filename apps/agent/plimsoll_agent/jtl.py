"""Reading results.jtl while JMeter is still writing it."""

from __future__ import annotations

import csv
import io
import sys
from collections.abc import Iterator
from dataclasses import dataclass

# JMeter's default CSV columns, read by name rather than position: the column
# set is configurable, and a positional read would silently mis-parse a plan
# that configured it differently.
# What JMeter's Transaction Controller writes as its own message. There is no
# column that says a row is one, and this text is not translated.
CONTROLLER_MESSAGE = "Number of samples in transaction"
REQUIRED = ("timeStamp", "elapsed", "label", "success")
# An assertion can quote a whole answer. Python refuses more than 128 KiB unless told
# otherwise, and JMeter has written it by then: it is in memory already.
csv.field_size_limit(sys.maxsize)


@dataclass(frozen=True)
class Sample:
    at: float
    label: str
    elapsed: int
    success: bool
    response_code: str
    message: str
    controller: bool = False
    # Running in the whole engine when it was written down.
    users: int | None = None
    # Which user of its thread group it was, from one.
    user: int | None = None
    thread: str = ""
    # Of a thread group that prepares or cleans up, and so none of the load.
    aside: bool = False


def _user(thread: str) -> int | None:
    """JMeter names a thread "Shoppers 1-57": the group, its number, and the user's."""
    number = thread.rpartition("-")[2]
    return int(number) if number.isdecimal() else None


class JtlReader:
    """Holds the header and any partial trailing line between reads.

    JMeter appends to the file as the run proceeds, so a read can land in the
    middle of a line. Keeping the remainder is what stops a torn row becoming
    a wrong sample.
    """

    def __init__(self) -> None:
        self._header: list[str] | None = None
        self._unfinished: list[str] = []
        # Whether what is unfinished ends inside quotes. A message may have line breaks.
        self._quoted = False

    def _rows(self, text: str) -> str:
        """Everything up to the last line break that ends a row. The rest is kept.

        What was kept has no such line break in it, so only what is new is looked at, and
        from its end. A page in an error text has thousands of lines, and counting from the
        beginning for each took a minute.
        """
        pieces = text.split('"')
        ends = len(text)
        quoted = self._quoted != (len(pieces) % 2 == 0)
        at_the_end = quoted
        for piece in reversed(pieces):
            begins = ends - len(piece)
            if not quoted and (last := piece.rfind("\n")) >= 0:
                rows = "".join([*self._unfinished, text[: begins + last]])
                self._unfinished = [text[begins + last + 1 :]]
                self._quoted = at_the_end
                return rows
            ends = begins - 1
            quoted = not quoted
        self._unfinished.append(text)
        self._quoted = at_the_end
        return ""

    def feed(self, text: str) -> Iterator[Sample]:
        complete = self._rows(text)
        for row in csv.reader(io.StringIO(complete)):
            if not row:
                continue
            if self._header is None:
                # Recognised by what it contains, not by what comes first: the
                # column set is configurable in order as well as in membership,
                # and keying on position would skip every row of a reordered
                # file rather than fail visibly.
                if all(name in row for name in REQUIRED):
                    self._header = row
                continue
            record = dict(zip(self._header, row, strict=False))
            if not all(key in record for key in REQUIRED):
                continue
            try:
                yield Sample(
                    # JMeter writes epoch milliseconds.
                    at=int(record["timeStamp"]) / 1000,
                    label=record["label"],
                    elapsed=int(record["elapsed"]),
                    success=record["success"] == "true",
                    response_code=record.get("responseCode", ""),
                    message=record.get("responseMessage", ""),
                    controller=record.get("responseMessage", "").startswith(CONTROLLER_MESSAGE),
                    users=int(record["allThreads"])
                    if record.get("allThreads", "").isdigit()
                    else None,
                    user=_user(record.get("threadName", "")),
                    thread=record.get("threadName", ""),
                )
            except ValueError:
                # A torn or malformed row. The JTL in object storage remains
                # authoritative, so dropping one here loses nothing recoverable.
                continue
