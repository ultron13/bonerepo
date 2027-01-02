"""A plan does not decide when the load ends."""

import asyncio
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from plimsoll_agent import execution
from plimsoll_agent.execution import execute
from plimsoll_executor.base import ExecutionContext, Outcome, Stage


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stands in for JMeter: a wrapper script, like the real one, that leaves
    its work to a child."""
    script = tmp_path / "jmeter"
    monkeypatch.setattr("plimsoll_executor.jmeter.JMETER_BINARY", str(script))
    monkeypatch.setattr(execution, "DEADLINE_GRACE_SECONDS", 0.2)
    monkeypatch.setattr(execution, "KILL_AFTER_SECONDS", 0.3)
    return script


def _write(script: Path, body: str) -> None:
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)


def _alive(pid: int) -> bool:
    status = Path(f"/proc/{pid}/status")
    return status.exists() and "State:\tZ" not in status.read_text()


def _context(tmp_path: Path, duration: int = 60) -> ExecutionContext:
    return ExecutionContext(
        plan_path=tmp_path / "plan.jmx",
        working_directory=tmp_path,
        output_directory=tmp_path / "out",
        threads=1,
        ramp_up_seconds=0,
        duration_seconds=duration,
    )


async def test_an_engine_that_finishes_is_believed(engine: Path, tmp_path: Path) -> None:
    _write(engine, "exit 0")
    assert await execute(_context(tmp_path), asyncio.Event()) is Outcome.COMPLETED
    _write(engine, "exit 1")
    assert await execute(_context(tmp_path), asyncio.Event()) is Outcome.FAILED


async def test_a_plan_that_never_ends_is_ended(engine: Path, tmp_path: Path) -> None:
    """It loops for ever and does not read the duration. The run still lasts as
    long as it was asked to, and no longer."""
    _write(engine, f"while true; do echo x >> {tmp_path}/out/results.jtl; sleep 0.05; done")
    began = time.monotonic()
    assert await execute(_context(tmp_path, duration=0), asyncio.Event()) is Outcome.COMPLETED
    assert time.monotonic() - began < 3


async def test_one_that_ignores_the_request_is_killed_with_its_children(
    engine: Path, tmp_path: Path
) -> None:
    child = tmp_path / "child.pid"
    _write(
        engine,
        "trap '' TERM\n"
        f"(trap '' TERM; while true; do sleep 0.05; done) & echo $! > {child}\n"
        "while true; do sleep 0.05; done",
    )
    stop = asyncio.Event()
    running = asyncio.create_task(execute(_context(tmp_path), stop))
    async with asyncio.timeout(5):
        while not child.exists() or not child.read_text().strip():  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    stop.set()
    assert await asyncio.wait_for(running, 5) is Outcome.COMPLETED
    await asyncio.sleep(0.1)
    assert not _alive(int(child.read_text()))


async def test_results_are_flushed_as_they_happen(engine: Path, tmp_path: Path) -> None:
    _write(engine, f'echo "$@" > {tmp_path}/arguments')
    await execute(_context(tmp_path), asyncio.Event())
    arguments = (tmp_path / "arguments").read_text()
    assert "-Jjmeter.save.saveservice.autoflush=true" in arguments
    assert "-Jjmeter.save.saveservice.output_format=csv" in arguments
    assert os.fspath(tmp_path / "out" / "results.jtl") in arguments


async def test_the_engine_is_told_the_secrets_and_nobody_else_is(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLIMSOLL_RUN_TOKEN", "the-run-token")
    _write(
        engine,
        f'echo "$@" > {tmp_path}/arguments; env > {tmp_path}/environment\n'
        'while [ "$1" != -q ]; do shift; done\n'
        # From a child, as the real wrapper starts a JVM.
        f'(cat "$2") > {tmp_path}/told',
    )
    context = replace(_context(tmp_path), variables={"TOKEN": "x" * 200_000})
    assert await execute(context, asyncio.Event()) is Outcome.COMPLETED
    assert (tmp_path / "told").read_text() == f"TOKEN={'x' * 200_000}\n"
    assert "TOKEN" not in (tmp_path / "arguments").read_text()
    assert "the-run-token" not in (tmp_path / "environment").read_text()


async def test_an_engine_that_never_reads_them_still_ends(engine: Path, tmp_path: Path) -> None:
    _write(engine, "exit 1")
    context = replace(_context(tmp_path), variables={"TOKEN": "x" * 200_000})
    async with asyncio.timeout(5):
        assert await execute(context, asyncio.Event()) is Outcome.FAILED


OVER = "INFO o.a.j.e.StandardJMeterEngine: Notifying test listeners of end of test"


async def test_an_engine_whose_users_are_never_answered_is_told_apart(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(execution, "SILENT_SECONDS", 0.1)
    out = tmp_path / "out"
    waits = "sleep 9"
    for body, ended in (
        # Silent, and never said that the test is over.
        (f"echo x > {out}/results.jtl; echo started > {out}/jmeter.log; {waits}", "UNANSWERED"),
        # Nobody was ever answered, so there is no result at all.
        (f"rm -f {out}/*; {waits}", "UNANSWERED"),
        # Done, and held by a plugin's thread. JMeter does that.
        (f"echo x > {out}/results.jtl; echo '{OVER}' > {out}/jmeter.log; {waits}", "COMPLETED"),
        # Still answering: a plan that never reads its duration.
        (f"while true; do echo x >> {out}/results.jtl; sleep 0.02; done", "COMPLETED"),
    ):
        out.mkdir(exist_ok=True)
        for left in out.iterdir():
            left.unlink()
        _write(engine, body)
        ended_as = await asyncio.wait_for(execute(_context(tmp_path, 0), asyncio.Event()), 5)
        assert ended_as.name == ended, body


async def test_somebody_who_stops_a_run_is_not_told_that_nobody_answered(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(execution, "SILENT_SECONDS", 0)
    _write(engine, "sleep 9")
    stop = asyncio.Event()
    stop.set()
    assert await asyncio.wait_for(execute(_context(tmp_path), stop), 5) is Outcome.COMPLETED


ARRIVING = (Stage(60, 5),)


async def test_more_users_at_once_than_allowed_end_the_load(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(execution, "CROWD_SECONDS", 0.05)
    _write(engine, "while true; do sleep 0.05; done")
    context = replace(_context(tmp_path), arrivals=ARRIVING, threads=10)
    at_once = [9, 10, 11]
    outcome = await asyncio.wait_for(
        execute(context, asyncio.Event(), lambda: at_once.pop(0) if len(at_once) > 1 else 11), 5
    )
    assert outcome is Outcome.CROWDED


async def test_users_who_wait_and_say_nothing_are_counted_too(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A target that answers nobody writes no results. Its users are threads all the same."""
    monkeypatch.setattr(execution, "CROWD_SECONDS", 0.05)
    monkeypatch.setattr(execution, "OWN_THREADS", 5)
    waiting = (
        "import threading, time\n"
        "for _ in range(20): threading.Thread(target=time.sleep, args=(9,)).start()"
    )
    _write(engine, f"{sys.executable} -c '{waiting}'")
    context = replace(_context(tmp_path), arrivals=ARRIVING, threads=10)
    assert await asyncio.wait_for(execute(context, asyncio.Event()), 5) is Outcome.CROWDED


async def test_a_number_of_users_is_the_plans_to_keep(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(execution, "CROWD_SECONDS", 0.01)
    _write(engine, "sleep 0.2")
    outcome = await execute(_context(tmp_path), asyncio.Event(), lambda: 1000)
    assert outcome is Outcome.COMPLETED


async def test_one_that_fills_the_disk_is_stopped_and_keeps_its_results(
    engine: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(execution, "DISK_SECONDS", 0.05)
    monkeypatch.setattr(execution, "WRITTEN_TO", tmp_path)
    _write(engine, f"head -c 300000 /dev/zero > {tmp_path}/out/results.jtl; sleep 9")
    context = replace(_context(tmp_path), most_on_disk=200_000)
    async with asyncio.timeout(5):
        assert await execute(context, asyncio.Event()) is Outcome.FULL
    assert (tmp_path / "out" / "results.jtl").stat().st_size == 300_000
    _write(engine, "sleep 0.3")
    context = replace(context, most_on_disk=2_000_000)
    assert await execute(context, asyncio.Event()) is Outcome.COMPLETED


@pytest.mark.parametrize(
    ("free", "expected"),
    [
        (execution.LEAST_FREE - 1, Outcome.NO_ROOM),
        (execution.LEAST_FREE, Outcome.COMPLETED),
    ],
)
async def test_it_stops_before_the_machine_has_no_room_left(
    tmp_path: Path,
    engine: Path,
    monkeypatch: pytest.MonkeyPatch,
    free: int,
    expected: Outcome,
) -> None:
    """JMeter swallows the error and goes on. The results that are there look whole."""
    monkeypatch.setattr(execution, "DISK_SECONDS", 0.05)
    monkeypatch.setattr(execution, "free_for", lambda _: free)
    _write(engine, "sleep 0.5")
    context = replace(_context(tmp_path), most_on_disk=None)
    assert await execute(context, asyncio.Event()) is expected


async def test_a_disk_that_was_full_at_the_end(
    tmp_path: Path, engine: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between the last look and the end."""
    monkeypatch.setattr(execution, "free_for", lambda _: 4096)
    _write(engine, "sleep 0.1")
    assert await execute(_context(tmp_path), asyncio.Event()) is Outcome.NO_ROOM
