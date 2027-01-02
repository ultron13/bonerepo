"""Running the engine, and winding it down when asked."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import time
from collections.abc import Callable
from pathlib import Path

from plimsoll_executor.base import ExecutionContext, Outcome
from plimsoll_executor.jmeter import DRAIN_SECONDS, LOG_NAME, RESULTS_NAME, JMeterExecutor

# The heap is sized from the container rather than fixed, because the container
# is sized by the pool. A fixed -Xmx larger than the limit is killed the moment
# the heap grows into it, and one smaller wastes what the operator paid for.
# Modern JVMs read the cgroup limit, so a percentage tracks whatever the pool
# was configured with -- and 75% leaves room for JMeter's own non-heap memory,
# the sample buffer, and the thread stacks a load generator is full of.
DEFAULT_JVM_ARGS = "-XX:InitialRAMPercentage=40 -XX:MaxRAMPercentage=75"


# After the planned duration: threads finish the request they are on.
DEADLINE_GRACE_SECONDS = 30
# Without a result for this long, at the end of that, nobody is being answered.
SILENT_SECONDS = 20
# What JMeter writes in its log when the last user has left.
TEST_IS_OVER = "Notifying test listeners of end of test"
# After being asked to stop. Long enough to write results, short enough that a
# plan which ignores the request is not still sending traffic a minute later.
KILL_AFTER_SECONDS = 30
# How often it is asked how many users are under way, when they keep arriving.
CROWD_SECONDS = 1.0
# How often it is asked how much is on the disk, and where that is. Nothing else in a
# generator can be written to, or on Docker is meant to be.
DISK_SECONDS = 5.0
WRITTEN_TO = Path("/tmp")  # noqa: S108
# The disk is the machine's, and others write to it. JMeter says nothing when a result does
# not fit, and goes on: what is missing then is missing from every count. So it ends while
# there is room for what is written until the next look, and for what comes after.
LEAST_FREE = 64 * 1_048_576
# With this at the very end, the last results may not have fitted.
NO_ROOM = 1_048_576
# Threads of the engine that are nobody's: its collectors, compilers and listeners.
OWN_THREADS = 100
# What JMeter calls the ones that fetch a page's pictures beside a user.
HELPERS = "ResDownload"


def on_disk(directory: Path) -> int:
    """Bytes that its files take, whoever wrote them. They come and go meanwhile."""
    found = 0
    for parent, _, names in os.walk(directory, onerror=lambda _: None):
        for name in names:
            with contextlib.suppress(OSError):
                found += os.lstat(os.path.join(parent, name)).st_blocks * 512
    return found


def free_for(directory: Path) -> int:
    return shutil.disk_usage(directory).free


def threads(group: int) -> int:
    """How many there are in every process of a group.

    A target that answers nobody writes no results, so its results cannot say how many
    wait for it. Each of them holds a thread, and one that is done is given to the next.
    """
    found = 0
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        with contextlib.suppress(OSError, ValueError, IndexError):
            # After the name, which may hold anything: state, parent, group.
            if int((process / "stat").read_text().rpartition(")")[2].split()[2]) != group:
                continue
            for thread in (process / "task").iterdir():
                with contextlib.suppress(OSError):
                    found += not (thread / "comm").read_text().startswith(HELPERS)
    return found


def _still_waiting(output: Path) -> bool:
    """Whether users of an engine that will not end wait for an answer.

    Not every one that has to be ended does. A plan that never reads its duration goes on,
    and its results with it. And one can be done and stay, held by a plugin's thread: it
    has said then that the test is over.
    """
    with contextlib.suppress(OSError):
        if time.time() - (output / RESULTS_NAME).stat().st_mtime < SILENT_SECONDS:
            return False
    with contextlib.suppress(OSError), (output / LOG_NAME).open(errors="replace") as log:
        return not any(TEST_IS_OVER in line for line in log)
    return True


def _tell(descriptor: int, content: bytes) -> None:
    # An engine that ended without reading has already said what matters.
    with contextlib.suppress(BrokenPipeError), os.fdopen(descriptor, "wb") as pipe:
        pipe.write(content)


async def _start(
    command: list[str], context: ExecutionContext, private: int
) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *command,
        cwd=str(context.working_directory),
        # JMeter writes its own log through -j, which is uploaded as an
        # artifact. A pipe nothing drains fills and wedges the engine, so
        # neither stream is piped here.
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        # `bin/jmeter` is a shell wrapper that forks the JVM rather than
        # exec'ing it, so signalling the process we spawned can leave the JVM
        # running and reparented. Its own session makes the whole tree
        # addressable, and the group is what gets signalled below.
        start_new_session=True,
        pass_fds=[private],
        # The plan is somebody else's program, and this agent's own settings --
        # its run token among them -- are not something it needs.
        env={
            **{key: value for key, value in os.environ.items() if not key.startswith("PLIMSOLL_")},
            "JVM_ARGS": os.environ.get("JVM_ARGS", DEFAULT_JVM_ARGS),
        },
    )


async def execute(
    context: ExecutionContext,
    stop: asyncio.Event,
    under_way: Callable[[], int] = lambda: 0,
) -> Outcome:
    """Run the engine, and wind it down on request.

    A stop is a graceful shutdown: JMeter is asked to finish, and its results
    are kept. One that does not finish is killed. The duration is enforced here
    and not left to the plan, because a plan that loops for ever and never reads
    ${__P(duration)} would otherwise send traffic until somebody noticed.

    So is the most users at once, when they keep arriving: JMeter starts another whatever
    becomes of the rest. `under_way` is how many its results spoke of last.
    """
    executor = JMeterExecutor()
    context.output_directory.mkdir(parents=True, exist_ok=True)
    # The stored values go through a pipe: not on a command line, which a process
    # list shows, and not in a file, which outlives the reading of it.
    reading, writing = os.pipe()
    try:
        process = await _start(executor.command(context, f"/dev/fd/{reading}"), context, reading)
    except BaseException:
        os.close(writing)
        raise
    finally:
        os.close(reading)
    # On its own, because an engine that never reads would hold up whoever writes.
    telling = asyncio.create_task(
        asyncio.to_thread(_tell, writing, executor.private_input(context))
    )

    ended_by_us = crowded = unanswered = full = no_room = False
    halt = asyncio.Event()

    def tell(received: signal.Signals) -> None:
        # The group, by the leader's id: that stays valid while any member of
        # it lives, including a JVM whose wrapper script has already gone.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, received)

    async def hold_the_ceiling() -> None:
        nonlocal crowded
        while not halt.is_set():
            await asyncio.sleep(CROWD_SECONDS)
            if (
                under_way() > context.threads
                or await asyncio.to_thread(threads, process.pid) > context.threads + OWN_THREADS
            ):
                crowded = True
                halt.set()

    async def hold_the_disk(most: int | None) -> None:
        nonlocal full, no_room
        while not halt.is_set():
            await asyncio.sleep(DISK_SECONDS)
            full = most is not None and await asyncio.to_thread(on_disk, WRITTEN_TO) > most
            no_room = await asyncio.to_thread(free_for, context.output_directory) < LEAST_FREE
            if full or no_room:
                halt.set()

    async def pass_on() -> None:
        await stop.wait()
        halt.set()

    async def wind_down() -> None:
        nonlocal ended_by_us, unanswered
        allowed = context.duration_seconds + DEADLINE_GRACE_SECONDS
        if context.arrivals:
            allowed += DRAIN_SECONDS
        try:
            await asyncio.wait_for(halt.wait(), timeout=allowed)
        except TimeoutError:
            unanswered = await asyncio.to_thread(_still_waiting, context.output_directory)
        ended_by_us = True
        tell(signal.SIGTERM)
        await asyncio.sleep(KILL_AFTER_SECONDS)
        tell(signal.SIGKILL)

    watchers = [
        asyncio.create_task(wind_down()),
        asyncio.create_task(pass_on()),
        asyncio.create_task(hold_the_disk(context.most_on_disk)),
    ]
    if context.arrivals:
        watchers.append(asyncio.create_task(hold_the_ceiling()))
    try:
        await process.wait()
    finally:
        for watcher in watchers:
            watcher.cancel()
        tell(signal.SIGKILL)
        await telling

    if full:
        return Outcome.FULL
    if no_room or await asyncio.to_thread(free_for, context.output_directory) < NO_ROOM:
        return Outcome.NO_ROOM
    if crowded:
        return Outcome.CROWDED
    if unanswered:
        return Outcome.UNANSWERED
    if ended_by_us:
        # The engine exits non-zero because we signalled it, and an exit code
        # that reports our own request back to us says nothing about the run.
        # A stop keeps what it measured -- that is the whole difference between
        # stop and cancel.
        return Outcome.COMPLETED
    return executor.interpret(process.returncode or 0)
