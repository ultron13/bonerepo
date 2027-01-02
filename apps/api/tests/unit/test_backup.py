"""The scripts that back up and restore, with everything they ask replaced by what a test says.

They are what an upgrade relies on, and `make server-test` runs them for real."""

from __future__ import annotations

import io
import os
import runpy
import shutil
import subprocess
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from plimsoll_api import storage

ROOT = Path(__file__).parents[4]
STREAM = ROOT / "scripts/stream-objects.py"
RESTORE = ROOT / "scripts/restore-objects.py"


class Store:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.cleared: set[str] = set()
        self.broken: set[str] = set()
        self.uploaded: list[str] = []

    def list_prefix(self, prefix: str) -> list[dict[str, Any]]:
        when = datetime(2026, 12, 31, tzinfo=UTC)
        return [
            {"key": key, "size": len(content), "lastModified": when}
            for key, content in self.files.items()
            if key.startswith(prefix)
        ]

    def download_file(self, key: str, target: Path) -> None:
        if key in self.cleared:
            del self.files[key]
        if key in self.cleared | self.broken:
            raise OSError("no such file")
        target.write_bytes(self.files[key])

    def upload_file(self, source: Path, key: str) -> None:
        self.files[key] = source.read_bytes()
        self.uploaded.append(key)


def _run(monkeypatch: pytest.MonkeyPatch, store: Store, *arguments: str) -> bytes:
    said = io.BytesIO()
    monkeypatch.setattr(storage, "list_prefix", store.list_prefix)
    monkeypatch.setattr(storage, "download_file", store.download_file)
    monkeypatch.setattr(sys, "argv", ["-c", *arguments])
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(said, write_through=True))
    runpy.run_path(str(STREAM))
    sys.stdout.flush()
    return said.getvalue()


def test_every_file_comes_out_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"runs/1/a.jtl": b"x" * 70_000, "runs/1/empty": b"", "bundles/é.zip": b"zip"}
    store = Store(dict(files))
    assert _run(monkeypatch, store, "size").strip() == b"70003"
    with tarfile.open(fileobj=io.BytesIO(_run(monkeypatch, store))) as archive:
        found = {entry.name: archive.extractfile(entry).read() for entry in archive}  # type: ignore[union-attr]
    assert found == files


def test_one_that_was_cleared_meanwhile_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store({"runs/1/old": b"old", "runs/2/new": b"new"})
    store.cleared = {"runs/1/old"}
    with tarfile.open(fileobj=io.BytesIO(_run(monkeypatch, store))) as archive:
        assert archive.getnames() == ["runs/2/new"]


def test_one_that_cannot_be_read_is_not_kept_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store({"runs/1/a": b"a"})
    store.broken = {"runs/1/a"}
    with pytest.raises(OSError, match="no such file"):
        _run(monkeypatch, store)


@pytest.mark.parametrize("key", ["../outside", "/etc/passwd", "runs/../../outside"])
def test_a_key_does_not_leave_the_directory(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    with pytest.raises(SystemExit, match="leaves the directory"):
        _run(monkeypatch, Store({key: b"x"}))


def _put(monkeypatch: pytest.MonkeyPatch, store: Store, given: bytes, *arguments: str) -> str:
    said = io.StringIO()
    monkeypatch.setattr(storage, "ensure_bucket", lambda: None)
    monkeypatch.setattr(storage, "list_prefix", store.list_prefix)
    monkeypatch.setattr(storage, "upload_file", store.upload_file)
    monkeypatch.setattr(sys, "argv", ["-c", *arguments])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(given), encoding="utf-8"))
    monkeypatch.setattr(sys, "stdout", said)
    runpy.run_path(str(RESTORE))
    return said.getvalue().strip()


def _tar(files: dict[str, bytes]) -> bytes:
    into = io.BytesIO()
    with tarfile.open(fileobj=into, mode="w") as making:
        folder = tarfile.TarInfo("./runs")
        folder.type = tarfile.DIRTYPE
        making.addfile(folder)
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            making.addfile(entry, io.BytesIO(content))
    return into.getvalue()


def test_every_file_goes_back_and_none_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file never changes, so what is there needs no room and no time."""
    files = {"runs/1/a.jtl": b"x" * 3_000_000, "runs/1/empty": b"", "bundles/é.zip": b"zip"}
    store = Store({"runs/1/a.jtl": files["runs/1/a.jtl"], "bundles/é.zip": b"cut"[:2]})
    listed = "".join(f"{len(content)} ./{name}\n" for name, content in files.items()).encode()
    assert _put(monkeypatch, store, listed, "missing") == "3"
    given = _tar({f"./{name}": content for name, content in files.items()})
    # As many as the backup has, which is what restore.sh compares.
    assert _put(monkeypatch, store, given) == "3 object(s)"
    assert store.files == files
    assert sorted(store.uploaded) == ["bundles/é.zip", "runs/1/empty"]


@pytest.mark.parametrize("name", ["../outside", "/etc/passwd"])
def test_nothing_else_is_taken_from_an_archive(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    with pytest.raises(SystemExit, match="not a file of a backup"):
        _put(monkeypatch, Store({}), _tar({name: b"x"}))


# In place of `docker compose ...`, and saying what the test tells it.
COMPOSE = """#!/usr/bin/env bash
case "$*" in
  *pg_dumpall*) echo 'CREATE ROLE plimsoll_app;' ;;
  *pg_dump*) echo dump ;;
  *pg_database_size*) echo "$DATABASE_BYTES" ;;
  *" size") echo 5 ;;
  *python*) [ -z "$STREAM_FAILS" ] || { head -c 700 "$ARCHIVE"; exit 1; }; cat "$ARCHIVE" ;;
  *) exit 9 ;;
esac
"""


def _backup(tmp_path: Path, **said: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    compose = tmp_path / "compose"
    compose.write_text(COMPOSE)
    compose.chmod(0o700)
    archive = tmp_path / "archive.tar"
    with tarfile.open(archive, "w") as making:
        entry = tarfile.TarInfo("runs/1/a.jtl")
        entry.size = 5
        making.addfile(entry, io.BytesIO(b"12345"))
    into = tmp_path / "backup"
    bash = shutil.which("bash")
    assert bash is not None
    asked = {"DATABASE_BYTES": "1000", "STREAM_FAILS": "", "ARCHIVE": str(archive)} | said
    done = subprocess.run(  # noqa: S603
        [bash, str(ROOT / "scripts/backup.sh"), str(into)],
        env={"PATH": os.environ["PATH"], "COMPOSE": str(compose)} | asked,
        capture_output=True,
        text=True,
        check=False,
    )
    return done, into


def test_a_backup_has_its_parts(tmp_path: Path) -> None:
    done, into = _backup(tmp_path)
    assert done.returncode == 0, done.stderr
    assert (into / "objects/runs/1/a.jtl").read_bytes() == b"12345"
    assert (into / "plimsoll.dump").read_text() == "dump\n"
    assert "plimsoll_app" in (into / "roles.sql").read_text()
    # Written last, so what has one is whole.
    said = (into / "MANIFEST").read_text().splitlines()
    assert {"dump_bytes=5", "files=1", "database_bytes=1000"} <= set(said)


def test_nothing_is_written_when_there_is_no_room(tmp_path: Path) -> None:
    done, into = _backup(tmp_path, DATABASE_BYTES=str(2**60))
    assert done.returncode == 1
    assert "Nothing was backed up" in done.stderr
    assert not into.exists()


def test_a_store_that_breaks_off_is_a_failure(tmp_path: Path) -> None:
    done, into = _backup(tmp_path, STREAM_FAILS="yes")
    assert done.returncode != 0
    assert not (into / "MANIFEST").exists()


# The same for a restore. What changes something is written down.
RESTORING = """#!/usr/bin/env bash
case "$*" in
  *test_runs*) echo "$RUNS" ;;
  *postgres*df*) printf 'Filesystem 1K Used Available\\n/dev/a 99999999 1 %s 1%% /\\n' "$FREE" ;;
  *objectstore*df*)
    [ -n "$STORE" ] || exit 1
    printf 'Filesystem 1K Used Available\\n%s 99999999 1 %s 1%% /\\n' "$STORE" "$STORE_FREE" ;;
  *pg_database_size*) echo "$HELD" ;;
  *" missing") cat >/dev/null; [ -n "$MISSING" ] || exit 1; echo "$MISSING" ;;
  *python*) cat >/dev/null; echo files >> "$LOG"; echo '1 object(s)' ;;
  *DROP*) echo dropped >> "$LOG" ;;
  *"pg_restore -f /dev/null"*) cat >/dev/null; exit "$BROKEN" ;;
  *) cat >/dev/null ;;
esac
"""
MB = 1024


def _restore(tmp_path: Path, **said: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Of a database of 100 MB and files of 50 MB, which a test makes smaller or larger."""
    compose, log, source = tmp_path / "compose", tmp_path / "log", tmp_path / "backup"
    compose.write_text(RESTORING)
    compose.chmod(0o700)
    log.touch()
    (source / "objects/runs/1").mkdir(parents=True)
    with (source / "objects/runs/1/a.jtl").open("wb") as large:
        large.truncate(50 * 2**20)
    (source / "plimsoll.dump").write_bytes(b"x" * 2**20)
    manifest = said.pop("MANIFEST", f"database_bytes={100 * 2**20}\n")
    if manifest != "none":
        (source / "MANIFEST").write_text(manifest)
    asked = {
        "RUNS": "0",
        "BROKEN": "0",
        "FREE": str(300 * MB),
        "HELD": "0",
        "STORE": "/dev/a",
        "STORE_FREE": str(300 * MB),
        "MISSING": str(50 * 2**20),
    } | said
    bash = shutil.which("bash")
    assert bash is not None
    done = subprocess.run(  # noqa: S603
        [bash, str(ROOT / "scripts/restore.sh"), str(source)],
        env={"PATH": os.environ["PATH"], "COMPOSE": str(compose), "LOG": str(log)} | asked,
        capture_output=True,
        text=True,
        check=False,
    )
    return done, log.read_text().split()


@pytest.mark.parametrize(
    ("said", "goes"),
    [
        ({}, True),
        # The database, as much again for its journal, and the files, on one disk.
        ({"FREE": str(251 * MB)}, True),
        ({"FREE": str(249 * MB)}, False),
        # What is there and goes makes room, and a file that is there needs none.
        ({"FREE": str(160 * MB), "HELD": str(100 * 2**20)}, True),
        ({"FREE": str(210 * MB), "MISSING": "0"}, True),
        # The application does not say, so all are counted.
        ({"FREE": str(210 * MB), "MISSING": ""}, False),
        # Two disks, each for itself.
        ({"FREE": str(210 * MB), "STORE": "/dev/b", "STORE_FREE": str(60 * MB)}, True),
        ({"FREE": str(210 * MB), "STORE": "/dev/b", "STORE_FREE": str(40 * MB)}, False),
        # A store in a cloud.
        ({"FREE": str(210 * MB), "STORE": ""}, True),
        # An older backup does not say how large its database was. This one's dump has 1 MB.
        ({"FREE": str(60 * MB), "MANIFEST": "roles=roles.sql\n"}, True),
        ({"FREE": str(55 * MB), "MANIFEST": "roles=roles.sql\n"}, False),
        ({"FREE": "0", "SKIP_ROOM": "1"}, True),
        ({"RUNS": "4"}, False),
    ],
)
def test_a_restore_looks_before_it_changes_anything(
    tmp_path: Path, said: dict[str, str], goes: bool
) -> None:
    """The database was replaced by then, and the disk full."""
    done, changed = _restore(tmp_path, **said)
    assert changed == (["dropped", "files"] if goes else []), done.stderr
    assert done.returncode == (0 if goes else 3), done.stderr


@pytest.mark.parametrize(("ended", "starts"), [(0, True), (3, True), (1, False)])
def test_a_server_starts_again_unless_a_restore_broke_off(
    tmp_path: Path, ended: int, starts: bool
) -> None:
    tree = tmp_path / "tree"
    shutil.copytree(ROOT / "infrastructure/single-server", tree / "infrastructure/single-server")
    (tree / "scripts").mkdir()
    (tree / "scripts/restore.sh").write_text(f"#!/usr/bin/env bash\nexit {ended}\n")
    (tree / "scripts/restore.sh").chmod(0o700)
    script = tree / "infrastructure/single-server/server.sh"
    # Docker is not here. What asks for it says so instead.
    replaced = 'case "${1:-}" in\n'
    stand_ins = 'compose() { echo "$*"; }\nup() { echo started; }\n'
    script.write_text(script.read_text().replace(replaced, stand_ins + replaced, 1))
    kept = tmp_path / "server"
    (kept / "backup").mkdir(parents=True)
    (kept / "settings.env").write_text("PLIMSOLL_SERVER_VERSION=0.0.1\n")
    done = subprocess.run(  # noqa: S603
        [str(script), "restore", str(kept / "backup")],
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "PLIMSOLL_SERVER_DIR": str(kept)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert "stop proxy worker" in done.stdout, done.stderr
    assert ("started" in done.stdout) is starts, done.stdout + done.stderr
    assert (done.returncode == 0) is (ended == 0)


@pytest.mark.parametrize("room", [True, False])
def test_an_upgrade_does_not_begin_without_its_backup(tmp_path: Path, room: bool) -> None:
    """The server's script asks whether the backup worked, and there `set -e` is off."""
    tree = tmp_path / "tree"
    for name in ("scripts", "infrastructure/single-server"):
        shutil.copytree(ROOT / name, tree / name)
    (tree / "apps/api/plimsoll_api").mkdir(parents=True)
    shutil.copy(ROOT / "apps/api/plimsoll_api/config.py", tree / "apps/api/plimsoll_api/config.py")
    (tree / "scripts/backup.sh").write_text(f"#!/usr/bin/env bash\nexit {0 if room else 1}\n")
    script = tree / "infrastructure/single-server/server.sh"
    # What comes after the backup, and what needs Docker, replaced by a word.
    text = script.read_text().replace("installed; needs\n", "installed\n", 1)
    script.write_text(text.replace("    images\n    up\n", "    echo went on; exit 0\n", 1))
    kept = tmp_path / "server"
    kept.mkdir()
    (kept / "settings.env").write_text("PLIMSOLL_SERVER_VERSION=0.0.1\n")
    done = subprocess.run(  # noqa: S603
        [str(script), "upgrade"],
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "PLIMSOLL_SERVER_DIR": str(kept)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert ("went on" in done.stdout) is room, done.stdout + done.stderr
    assert (done.returncode == 0) is room
    # Which version it is stays as it was, so that `start` starts what is there.
    assert ("VERSION=0.0.1" in (kept / "settings.env").read_text()) is not room


@pytest.mark.parametrize(
    ("said", "goes", "why"),
    [
        ({"MANIFEST": f"dump_bytes={2**20}\nfiles=1\n"}, True, ""),
        # Up to 0.1.18 a backup does not say how much it has.
        ({"MANIFEST": "taken_at=2026-12-31T00:00:00Z\n"}, True, ""),
        ({"MANIFEST": "none"}, False, "no MANIFEST"),
        ({"MANIFEST": f"dump_bytes={2**21}\n"}, False, "has 1048576 of 2097152 bytes"),
        ({"MANIFEST": "files=3\n"}, False, "has 1 of its 3 files"),
        ({"BROKEN": "1"}, False, "cannot be read to the end"),
        ({"MANIFEST": "none", "BROKEN": "1", "SKIP_WHOLE": "1"}, True, ""),
    ],
)
def test_half_a_backup_replaces_nothing(
    tmp_path: Path, said: dict[str, str], goes: bool, why: str
) -> None:
    """It was found out when the database that worked was gone."""
    done, did = _restore(tmp_path, **said)
    assert done.returncode == (0 if goes else 3), done.stderr
    assert did == (["dropped", "files"] if goes else [])
    assert why in done.stderr
