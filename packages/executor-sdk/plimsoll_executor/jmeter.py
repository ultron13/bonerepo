"""Apache JMeter, driven headless, one process per generator."""

from __future__ import annotations

import os
from pathlib import Path

from plimsoll_executor.base import ExecutionContext, Executor, Outcome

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
]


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
