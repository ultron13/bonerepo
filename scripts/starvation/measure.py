"""What a load generator that is short of processor makes of a target that always takes
50 ms. ADR-0011 has the figures this gave.

    sudo python3 scripts/starvation/measure.py 0.5 20 40 120      # half a processor
    sudo python3 scripts/starvation/measure.py 2 40 --neighbours 2

Needs gcc, a JDK, and version 1 control groups that may be written to. The generator is
a small stand-in for JMeter; `test_a_generator_that_was_the_limit_is_not_blamed_on_the_target`
asks the same of the real one."""

from __future__ import annotations

import argparse
import csv
import itertools
import os
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).parent
CPU = Path("/sys/fs/cgroup/cpu/starvation")
USED = Path("/sys/fs/cgroup/cpuacct/starvation")
EACH_SECONDS = 5
RUN_SECONDS = 30


def reading() -> tuple[float, float, int, int, int]:
    said = dict(line.split() for line in (CPU / "cpu.stat").read_text().splitlines())
    waited = Path("/proc/pressure/cpu").read_text().splitlines()[0].rsplit("=", 1)[1]
    used = int((USED / "cpuacct.usage").read_text()) / 1e9
    return time.time(), used, int(said["nr_periods"]), int(said["nr_throttled"]), int(waited)


def inside() -> None:
    for group in (CPU, USED):
        (group / "cgroup.procs").write_text(str(os.getpid()))


def measure(users: int, cpus: float, work: Path) -> None:
    results = work / f"{users}.csv"
    command = ["java", "-Dhttp.maxConnections=2000", "-cp", str(work), "Generator"]
    engine = subprocess.Popen(  # noqa: S603
        [*command, str(users), str(RUN_SECONDS), str(results)],
        preexec_fn=inside,
    )
    looks = [reading()]
    while engine.poll() is None:
        time.sleep(EACH_SECONDS)
        looks.append(reading())
    with results.open() as handle:
        rows = [(int(r["timeStamp"]) / 1000, int(r["elapsed"])) for r in csv.DictReader(handle)]
    for before, after in itertools.pairwise(looks):
        took = after[0] - before[0]
        read = sorted(ms for at, ms in rows if before[0] <= at < after[0])
        if len(read) < 100:
            continue
        busy = (after[1] - before[1]) / took / cpus
        held = (after[3] - before[3]) / max(after[2] - before[2], 1)
        waited = (after[4] - before[4]) / 1e6 / took
        p50, p95, p99 = (read[int(len(read) * share)] for share in (0.5, 0.95, 0.99))
        print(
            f"{users:6} {busy:5.0%} {held:5.0%} {waited:7.0%} {len(read):8} {p50:5} {p95:5} {p99:5}"
        )


def main() -> None:
    asked = argparse.ArgumentParser(description=__doc__)
    asked.add_argument("cpus", type=float)
    asked.add_argument("users", type=int, nargs="+")
    asked.add_argument("--neighbours", type=int, default=0)
    given = asked.parse_args()

    for group in (CPU, USED):
        group.mkdir(exist_ok=True)
    (CPU / "cpu.cfs_quota_us").write_text(str(int(given.cpus * 100_000)))
    others: list[subprocess.Popen[bytes]] = []
    with tempfile.TemporaryDirectory() as made:
        work = Path(made)
        subprocess.run(["gcc", "-O2", "-o", work / "target", HERE / "Target.c"], check=True)  # noqa: S603, S607
        subprocess.run(["javac", "-d", work, HERE / "Generator.java"], check=True)  # noqa: S603, S607
        others.append(subprocess.Popen([work / "target"]))  # noqa: S603
        try:
            for _ in range(given.neighbours):
                others.append(subprocess.Popen(["sh", "-c", "while :; do :; done"]))  # noqa: S607
            print(" users  busy  held waiting requests   p50   p95   p99")
            for users in given.users:
                measure(users, given.cpus, work)
        finally:
            for other in others:
                other.kill()
                other.wait()
    for group in (CPU, USED):
        group.rmdir()


if __name__ == "__main__":
    main()
