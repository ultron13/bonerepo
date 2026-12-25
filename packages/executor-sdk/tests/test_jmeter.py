"""The JMeter invocation, as ADR-0006 fixes it.

Pure string building, and worth testing precisely: a wrong property name does
not fail, it silently runs the plan's own defaults instead of the workload the
operator asked for.
"""

import re
from dataclasses import replace
from pathlib import Path

from plimsoll_executor.base import ExecutionContext, Outcome
from plimsoll_executor.jmeter import JMeterExecutor

CONTEXT = ExecutionContext(
    plan_path=Path("/work/perf/checkout.jmx"),
    working_directory=Path("/work/perf"),
    output_directory=Path("/out"),
    threads=250,
    ramp_up_seconds=60,
    duration_seconds=600,
    variables={"API_HOST": "demo-target", "API_TOKEN": "secret-value"},
)


def test_the_command_is_headless_and_names_the_plan() -> None:
    command = JMeterExecutor().command(CONTEXT, "/dev/fd/9")
    assert command[0].endswith("jmeter")
    assert "-n" in command
    assert "-t" in command
    assert command[command.index("-t") + 1] == "/work/perf/checkout.jmx"


def test_the_workload_travels_as_properties() -> None:
    command = JMeterExecutor().command(CONTEXT, "/dev/fd/9")
    assert "-Jthreads=250" in command
    assert "-Jrampup=60" in command
    assert "-Jduration=600" in command


def test_variables_travel_out_of_sight() -> None:
    """JMeter writes every -J to its log with its value, and the log is an
    artifact anybody who can read the run can download."""
    command = JMeterExecutor().command(CONTEXT, "/dev/fd/9")
    assert command[command.index("-q") + 1] == "/dev/fd/9"
    assert not any("secret-value" in part or "API_TOKEN" in part for part in command)
    assert JMeterExecutor().private_input(CONTEXT) == (
        b"API\\u005fHOST=demo\\u002dtarget\nAPI\\u005fTOKEN=secret\\u002dvalue\n"
    )


def test_a_value_cannot_become_another_property() -> None:
    awkward = replace(CONTEXT, variables={"A": " x\nthreads=9\\ é😀#!:="})
    [line] = JMeterExecutor().private_input(awkward).decode("ascii").splitlines()
    name, _, value = line.partition("=")
    assert name == "A"
    # As Java does: each unit back to UTF-16.
    units = re.sub(r"\\u(....)", lambda found: chr(int(found[1], 16)), value)
    assert units.encode("utf-16", "surrogatepass").decode("utf-16") == awkward.variables["A"]


def test_the_jtl_is_written_where_the_agent_expects_it() -> None:
    command = JMeterExecutor().command(CONTEXT, "/dev/fd/9")
    assert command[command.index("-l") + 1] == "/out/results.jtl"


def test_the_plan_is_never_rewritten() -> None:
    """No flag here edits the plan; a plan that runs on the platform and a plan
    that runs on a tester's laptop must be the same bytes."""
    command = JMeterExecutor().command(CONTEXT, "/dev/fd/9")
    assert not any(flag in command for flag in ("-J-", "--forceDeleteResultFile"))
    assert command.count("-t") == 1


def test_the_artifacts_are_the_jtl_and_the_log() -> None:
    names = [path.name for path in JMeterExecutor().artifacts(CONTEXT)]
    assert names == ["results.jtl", "jmeter.log"]


def test_a_clean_exit_is_a_completed_run() -> None:
    assert JMeterExecutor().interpret(0) is Outcome.COMPLETED


def test_a_non_zero_exit_is_a_failed_generator() -> None:
    """Sampler errors inside a healthy run are results. This is JMeter itself
    failing -- a broken plan, a missing plugin, a bad property."""
    assert JMeterExecutor().interpret(1) is Outcome.FAILED
    assert JMeterExecutor().interpret(255) is Outcome.FAILED
