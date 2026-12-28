"""Apache JMeter, driven headless, one process per generator."""

from __future__ import annotations

import math
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

from plimsoll_executor.base import ExecutionContext, Executor, Outcome, Stage

JMETER_BINARY = os.environ.get("PLIMSOLL_JMETER_BINARY", "/opt/jmeter/bin/jmeter")
RESULTS_NAME = "results.jtl"
LOG_NAME = "jmeter.log"
RESULT_OPTIONS = [
    "output_format=csv",
    "print_field_names=true",
    "timestamp_format=ms",
    "autoflush=true",
    "label=true",
    "response_code=true",
    "response_message=true",
    "successful=true",
    "thread_counts=true",
    "thread_name=true",
    # The requests of a transaction that is their parent, which come after it. The steps of
    # a request come with them, and the agent leaves those out.
    "subresults=true",
]
# After the last arrival. JMeter cuts off whoever is under way when its schedule ends,
# and their requests are counted as failed: whoever waits longer than this has.
DRAIN_SECONDS = 15
# JMeter works out a whole ramp before it begins, eight bytes for each arrival.
MOST_IN_A_RAMP = 500_000


def _ramps(stages: Sequence[Stage]) -> Iterator[tuple[float, float, float]]:
    """From, to, and for how long: stages in pieces that fit in memory."""
    before = 0.0
    for stage in stages:
        start, end = before if stage.ramped else stage.per_second, stage.per_second
        pieces = max(math.ceil((start + end) / 2 * stage.seconds / MOST_IN_A_RAMP), 1)
        step = (end - start) / pieces
        for at in range(pieces):
            yield start + step * at, start + step * (at + 1), stage.seconds / pieces
        before = end


def _plain(number: float) -> str:
    # Its reader knows no exponents.
    return f"{number:.6f}".rstrip("0").rstrip(".")


def schedule(stages: Sequence[Stage]) -> str:
    """As the Open Model Thread Group reads it. At random moments and not evenly, which is
    how people come who do not know of each other, and so that several generators do not
    all send at the same instant."""
    ramps = " ".join(
        f"rate({_plain(start)}/sec) random_arrivals({_plain(seconds)} sec) rate({_plain(end)}/sec)"
        for start, end, seconds in _ramps(stages)
    )
    return f"{ramps} pause({DRAIN_SECONDS} sec)"


def arrivals(stages: Sequence[Stage]) -> int:
    """How many JMeter makes of it: whole ones, ramp by ramp."""
    return sum(int((start + end) / 2 * seconds) for start, end, seconds in _ramps(stages))


def _escaped(text: str) -> str:
    """As java.util.Properties reads it back: ASCII, with nothing in it that
    could end the line, begin a comment or be trimmed away."""
    units = text.encode("utf-16-be")
    codes = (int.from_bytes(units[at : at + 2]) for at in range(0, len(units), 2))
    return "".join(
        chr(code) if code < 128 and chr(code).isalnum() else f"\\u{code:04x}" for code in codes
    )


class JMeterExecutor(Executor):
    def command(self, context: ExecutionContext, private: str) -> list[str]:
        return [
            JMETER_BINARY,
            "-n",
            "-t",
            str(context.plan_path),
            "-l",
            str(context.output_directory / RESULTS_NAME),
            "-j",
            str(context.output_directory / LOG_NAME),
            # Read before the rest, so that a variable cannot be named "threads"
            # and change the workload.
            "-q",
            private,
            f"-Jthreads={context.threads}",
            f"-Jrampup={context.ramp_up_seconds}",
            f"-Jduration={context.duration_seconds}",
            *([f"-Jschedule={schedule(context.arrivals)}"] if context.arrivals else []),
            # The agent reads this file while it is being written, so its shape
            # is set here rather than inherited from whatever a build defaults
            # to, and each row is flushed: a stopped engine must not take the
            # last few seconds of results with it.
            *(f"-Jjmeter.save.saveservice.{option}" for option in RESULT_OPTIONS),
        ]

    def private_input(self, context: ExecutionContext) -> bytes:
        """Variables become properties for the same reason the workload does: the
        plan reads ${NAME}, and rewriting the plan to bake a value in would make
        the file unreproducible anywhere else.

        Not with -J. JMeter logs the value of every one it is given, and the log
        is an artifact. Of a properties file it logs the name.
        """
        return "".join(
            f"{_escaped(name)}={_escaped(value)}\n"
            for name, value in sorted(context.variables.items())
        ).encode("ascii")

    def artifacts(self, context: ExecutionContext) -> list[Path]:
        return [
            context.output_directory / RESULTS_NAME,
            context.output_directory / LOG_NAME,
        ]

    def interpret(self, exit_code: int) -> Outcome:
        return Outcome.COMPLETED if exit_code == 0 else Outcome.FAILED
