"""plimsoll-agent.

Register, fetch the staged bundle, refuse a target the policy does not permit,
run JMeter, upload what it produced, and report terminal state.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from plimsoll_agent import check
from plimsoll_agent.aggregation import Folder
from plimsoll_agent.bundle import BundleError, download
from plimsoll_agent.capacity import Watch
from plimsoll_agent.channel import Link, RegistrationRefused
from plimsoll_agent.errors import ErrorFolder
from plimsoll_agent.execution import execute
from plimsoll_agent.jtl import JtlReader
from plimsoll_agent.plan import prepare
from plimsoll_agent.scrub import Scrubber
from plimsoll_agent.targets import TargetRefused, refuse_blocked_addresses, refuse_disallowed
from plimsoll_agent.transactions import Transactions
from plimsoll_contracts.agent import AgentState, Command
from plimsoll_contracts.arrivals import ArrivalStage
from plimsoll_contracts.check import REPORT_NAME
from plimsoll_contracts.data import DataProblem, Distribution, Share, SharedOut, share_out
from plimsoll_contracts.jmx import PlanParseError, parse_plan_file
from plimsoll_contracts.metrics import WINDOW_SECONDS, SketchWindow
from plimsoll_executor.base import ExecutionContext, Outcome, Stage
from plimsoll_executor.jmeter import LOG_NAME, arrivals

WORK = Path("/tmp/run")  # noqa: S108 - the container's own tmpfs, not shared
OUTPUT = Path("/tmp/out")  # noqa: S108
UPLOAD_ATTEMPTS = 3
UPLOAD_CHUNK_BYTES = 1_048_576
# Per frame, so that a plan with a great many transactions sends several
# modest messages rather than one the other end refuses.
FRAME_ITEMS = 50
# A request is recorded when it ends but belongs to the window it started in.
# Waiting this long before closing a window lets most of them land in it.
LATE_SAMPLE_SECONDS = 2
FOLD_FINISH_SECONDS = 60
DRAIN_SECONDS = 60
RESULTS_NAME = "results.jtl"
# Not among what is uploaded: it holds everything that was said.
RECORDING = Path("/tmp/recording.xml")  # noqa: S108

logger = logging.getLogger("plimsoll.agent")


def _files_in(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir() if path.is_file())


def _read(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(UPLOAD_CHUNK_BYTES):
            yield chunk


async def _chunks(path: Path, scrubber: Scrubber) -> AsyncIterator[bytes]:
    """Read off the loop and never whole: a JTL can be larger than the memory
    this container was given."""
    chunks = scrubber.stream(_read(path))
    while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
        yield chunk


def _size(path: Path, scrubber: Scrubber) -> int:
    """How long it will be once scrubbed. Found by doing it: a cleaned copy
    could need more room than the container was given."""
    if not scrubber:
        return path.stat().st_size
    return sum(len(chunk) for chunk in scrubber.stream(_read(path)))


async def upload_artifacts(link: Link, directory: Path, scrubber: Scrubber) -> list[str]:
    """Returns what could not be uploaded. That is a warning, not a lost run:
    the load happened, and refusing to record it because a log did not transfer
    would destroy more than it protects.
    """
    failed: list[str] = []
    for path in await asyncio.to_thread(_files_in, directory):
        size = await asyncio.to_thread(_size, path, scrubber)
        for attempt in range(UPLOAD_ATTEMPTS):
            # A fresh link each time: they expire, and a long upload may be why.
            answer = await link.artifact_url(path.name)
            if answer is None:
                continue
            url, wanted = answer
            try:
                async with httpx.AsyncClient(timeout=300) as client:
                    response = await client.put(
                        url,
                        content=_chunks(path, scrubber),
                        # Object stores refuse a body whose length they are not
                        # told, and a stream does not announce its own.
                        headers={**wanted, "Content-Length": str(size)},
                    )
                response.raise_for_status()
                break
            except httpx.HTTPError as exc:
                logger.warning("uploading %s failed: %s", path.name, type(exc).__name__)
                await asyncio.sleep(2**attempt)
        else:
            failed.append(path.name)
    return failed


def _read_more(handle: object) -> str:
    text: str = handle.read()  # type: ignore[attr-defined]
    return text


async def _ship(link: Link, windows: list[SketchWindow], groups: list[dict[str, str]]) -> None:
    for start in range(0, len(windows), FRAME_ITEMS):
        batch = windows[start : start + FRAME_ITEMS]
        await link.send({"type": "metrics", "windows": [item.as_message() for item in batch]})
    for start in range(0, len(groups), FRAME_ITEMS):
        await link.send({"type": "errors", "groups": groups[start : start + FRAME_ITEMS]})


async def _fold_while_running(
    link: Link,
    folder: Folder,
    faults: ErrorFolder,
    results: Path,
    finished: asyncio.Event,
    scrubber: Scrubber,
    transactions: Transactions,
) -> None:
    """Tail the JTL beside JMeter and ship each window as it closes.

    Reading the file JMeter is writing is what makes the dashboard live; the
    same bytes reach object storage at the end regardless, so nothing here is
    the only copy of anything.
    """
    reader = JtlReader()
    handle = None

    def absorb(text: str) -> None:
        for written in reader.feed(text):
            if (sample := transactions.told_apart(written)) is None:
                continue
            sample = replace(
                sample,
                at=sample.at + link.clock.correction,
                message=scrubber.text(sample.message),
            )
            folder.record(sample)
            faults.record(sample)

    try:
        while True:
            last = finished.is_set()
            if handle is None and await asyncio.to_thread(results.exists):
                # Replaced rather than strict: a read can end inside a
                # character JMeter has only half written.
                handle = await asyncio.to_thread(results.open, "r", errors="replace")
            if handle is not None:
                # Parsing is work too. On the loop it would hold up the
                # heartbeat of a generator that is doing exactly what it should.
                await asyncio.to_thread(absorb, await asyncio.to_thread(_read_more, handle))
            if last:
                # Everything, closed or not: otherwise the end of every run
                # would be missing from it.
                await _ship(link, folder.drain_all(), faults.drain())
                return
            await _ship(link, folder.drain(link.clock.now() - LATE_SAMPLE_SECONDS), faults.drain())
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(finished.wait(), timeout=WINDOW_SECONDS)
    finally:
        if handle is not None:
            await asyncio.to_thread(handle.close)


async def _prepare(
    link: Link, registered: dict[str, Any]
) -> tuple[Path, dict[str, str], Scrubber, Transactions]:
    """Fetch the bundle and refuse anything the policy does not permit.

    Both happen before a single request leaves this container.
    """
    await link.report(AgentState.FETCHING)
    root = await asyncio.to_thread(
        download,
        str(registered["bundleUrl"]),
        sha256=str(registered["bundleSha256"]),
        into=WORK,
    )
    plan_file = root / str(registered["planPath"])
    variables = {str(k): str(v) for k, v in registered["variables"].items()}

    # Invariant 8's second gate. The hosts are read out of the plan about to be
    # executed, not from a list something else recorded earlier.
    try:
        summary = await asyncio.to_thread(parse_plan_file, plan_file, root)
    except (PlanParseError, OSError) as exc:
        raise BundleError(f"The plan could not be read: {exc}") from exc
    hosts = refuse_disallowed(
        summary,
        allowlist=[str(entry) for entry in registered["allowlist"]],
        allowed_elements=[str(entry) for entry in registered.get("allowedElements") or []],
        variables=variables,
    )
    await asyncio.to_thread(refuse_blocked_addresses, hosts)
    shared_out = [SharedOut.model_validate(item) for item in registered.get("sharedOut") or []]
    if shared_out:
        share = Share(
            ordinal=int(os.environ["PLIMSOLL_ORDINAL"]),
            generators=int(registered["generators"]),
            first_user=int(registered["firstUser"]),
            users=int(registered["assignedUsers"]),
            total_users=int(registered["totalUsers"]),
        )
        for item in shared_out:
            try:
                await asyncio.to_thread(
                    share_out, item, summary.data_sets, plan_file.parent, root, share
                )
            except (DataProblem, OSError) as exc:
                raise BundleError(f"{item.path} could not be shared out: {exc}.") from exc
    runnable = await asyncio.to_thread(
        prepare,
        plan_file,
        summary.undefined,
        [item.path for item in shared_out if item.distribution is Distribution.UNIQUE],
        RECORDING if registered.get("check") else None,
    )
    return (
        runnable,
        variables,
        Scrubber(variables, known=hosts),
        Transactions(summary.requests, summary.aside_groups),
    )


async def _watch(link: Link, folder: Folder, watch: Watch, finished: asyncio.Event) -> None:
    while not finished.is_set():
        try:
            watch.look(link.clock.now(), measuring=folder.recorded > 0)
        except Exception:
            # Not a reason to lose the run it is looking after.
            logger.exception("this generator could not look at itself")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(finished.wait(), timeout=WINDOW_SECONDS)


FULL = (
    "Stopped: a generator had written nearly as much to its disk as it may. A long test at a "
    "high rate has large results. Share it among more generators, take listeners that save "
    "to files out of the plan, or ask an operator for a higher PLIMSOLL_GENERATOR_DISK_LIMIT."
)
NO_ROOM = (
    "Stopped: the disk of the machine that this generator runs on is nearly full, and results "
    "that do not fit are lost without a word. Make room there. Old images, other containers and "
    "backups are what usually takes it."
)
CROWDED = (
    "Stopped: more users were under way at once than the test allows. They arrive faster than "
    "the target finishes with them. Either it is too slow for this rate, or the test needs a "
    "higher limit."
)


class ResultsUnread(Exception):
    """Load was sent and part of what came back was never counted."""


def _most_on_disk() -> int | None:
    """Less than what the runtime ends it for, so that it stops by itself first, keeps what
    it measured, and says why."""
    limit = os.environ.get("PLIMSOLL_DISK_LIMIT_BYTES")
    return int(limit) * 9 // 10 if limit else None


async def _generate(
    link: Link,
    registered: dict[str, Any],
    plan_file: Path,
    variables: dict[str, str],
    scrubber: Scrubber,
    transactions: Transactions,
) -> Outcome:
    finished = asyncio.Event()
    link.clock.settle()
    watch = Watch()
    duration = int(registered["durationSeconds"])
    folder = Folder(
        run_id=os.environ["PLIMSOLL_RUN_ID"],
        ordinal=int(os.environ["PLIMSOLL_ORDINAL"]),
        duration_seconds=duration,
    )
    stages = tuple(
        Stage(stage.seconds, stage.per_second, stage.ramped)
        for stage in map(ArrivalStage.model_validate, registered.get("arrivals") or [])
    )
    folding = asyncio.create_task(
        _fold_while_running(
            link,
            folder,
            ErrorFolder(),
            OUTPUT / RESULTS_NAME,
            finished,
            scrubber,
            transactions,
        )
    )

    def unread(reading: asyncio.Task[None]) -> None:
        # Nobody is counting any more, and nothing would notice a target that fails.
        if not reading.cancelled() and reading.exception() is not None:
            logger.error("the results cannot be read; ending the load")
            link.stop.set()

    folding.add_done_callback(unread)
    watching = asyncio.create_task(_watch(link, folder, watch, finished))
    begun = time.monotonic()
    try:
        outcome = await execute(
            ExecutionContext(
                plan_path=plan_file,
                working_directory=plan_file.parent,
                output_directory=OUTPUT,
                threads=int(registered["assignedUsers"]),
                ramp_up_seconds=int(registered["rampUpSeconds"]),
                duration_seconds=duration,
                arrivals=stages,
                most_on_disk=_most_on_disk(),
                variables=variables,
            ),
            link.stop,
            lambda: folder.users,
        )
    finally:
        loaded, over = time.monotonic() - begun, link.clock.now()
        # The folder gets to finish: its last pass carries the window JMeter
        # was still filling.
        finished.set()
        await watching
        try:
            await asyncio.wait_for(folding, timeout=FOLD_FINISH_SECONDS)
        except Exception as exc:
            logger.exception("the last results could not be summarised")
            raise ResultsUnread from exc
    said: dict[str, Any] = {
        **link.clock.report(),
        "first_request": folder.first,
        "loaded_seconds": loaded,
        "load_over": over,
    }
    if outcome is Outcome.UNANSWERED:
        said["unanswered"] = True
    if outcome is Outcome.COMPLETED and not link.stop.is_set():
        # One that was stopped had no chance to send them all.
        said |= {"arrivals_planned": arrivals(stages), "arrivals_made": folder.arrived}
    await link.report(AgentState.RUNNING, samples=folder.recorded, health=watch.report(said))
    return outcome


def _report_check(scrubber: Scrubber) -> None:
    report = check.read(RECORDING, OUTPUT / LOG_NAME, scrubber)
    RECORDING.unlink(missing_ok=True)
    (OUTPUT / REPORT_NAME).write_text(report.model_dump_json())


async def _conclude(link: Link, state: AgentState, reason: str | None = None) -> int:
    """The last word has to arrive: a generator that leaves without saying it
    has finished is indistinguishable from one that died."""
    await link.report(state, reason)
    if not await link.drain(within=DRAIN_SECONDS):
        logger.error("the control plane did not acknowledge the end of this generator")
    return 0 if state is AgentState.COMPLETED else 1


async def run_agent() -> int:
    async with Link(
        os.environ["PLIMSOLL_API_URL"],
        os.environ["PLIMSOLL_RUN_ID"],
        os.environ["PLIMSOLL_RUN_TOKEN"],
        int(os.environ["PLIMSOLL_ORDINAL"]),
    ) as link:
        try:
            registered = await link.registration()
        except (RegistrationRefused, TimeoutError) as exc:
            logger.error("this generator could not register: %s", exc)
            return 1

        try:
            plan_file, variables, scrubber, transactions = await _prepare(link, registered)
        except (BundleError, TargetRefused) as exc:
            # Refused before any traffic is generated, and said out loud: an
            # operator has to know which target or which digest was wrong.
            return await _conclude(link, AgentState.FAILED, str(exc))

        await link.report(AgentState.READY)
        if await link.wait_for_command() is not Command.START:
            return await _conclude(link, AgentState.COMPLETED, "Stopped before starting.")

        await link.report(AgentState.RUNNING)
        try:
            outcome = await _generate(
                link, registered, plan_file, variables, scrubber, transactions
            )
        except OSError as exc:
            return await _conclude(link, AgentState.FAILED, f"JMeter could not be started: {exc}")
        except ResultsUnread:
            # Capacity whose results are missing is capacity lost, and is said so
            # rather than left out of a verdict that looks whole.
            await upload_artifacts(link, OUTPUT, scrubber)
            return await _conclude(
                link,
                AgentState.FAILED,
                "Its results could not be read, and it stopped sending load.",
            )
        if registered.get("check"):
            await asyncio.to_thread(_report_check, scrubber)
        missing = await upload_artifacts(link, OUTPUT, scrubber)
        if outcome is Outcome.CROWDED:
            return await _conclude(link, AgentState.FAILED, CROWDED)
        if outcome is Outcome.FULL:
            return await _conclude(link, AgentState.FAILED, FULL)
        if outcome is Outcome.NO_ROOM:
            return await _conclude(link, AgentState.FAILED, NO_ROOM)
        if outcome not in (Outcome.COMPLETED, Outcome.UNANSWERED):
            return await _conclude(
                link, AgentState.FAILED, "JMeter exited with an error; see jmeter.log."
            )
        reason = f"Not uploaded: {', '.join(missing)}." if missing else None
        return await _conclude(link, AgentState.COMPLETED, reason)


def main() -> int:
    if os.environ.get("PLIMSOLL_SLEEP_FOREVER"):
        # A generator with no run to join, used by the runtime's own tests.
        asyncio.run(asyncio.sleep(3600))
        return 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # It logs whole addresses, and ours are signed: each is a key to one object.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return asyncio.run(run_agent())


if __name__ == "__main__":
    sys.exit(main())
