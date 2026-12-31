"""The scripts that back up, with everything they ask replaced by what a test says.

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


class Store:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.cleared: set[str] = set()
        self.broken: set[str] = set()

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
    assert (into / "MANIFEST").exists()


def test_nothing_is_written_when_there_is_no_room(tmp_path: Path) -> None:
    done, into = _backup(tmp_path, DATABASE_BYTES=str(2**60))
    assert done.returncode == 1
    assert "Nothing was backed up" in done.stderr
    assert not into.exists()


def test_a_store_that_breaks_off_is_a_failure(tmp_path: Path) -> None:
    done, into = _backup(tmp_path, STREAM_FAILS="yes")
    assert done.returncode != 0
    assert not (into / "MANIFEST").exists()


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
