"""Files that go back into the store."""

import os
from pathlib import Path

import pytest

from plimsoll_api import objects


@pytest.fixture
def given(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    keys: list[str] = []
    monkeypatch.setattr(objects.storage, "ensure_bucket", lambda: None)
    monkeypatch.setattr(objects.storage, "upload_file", lambda _, key: keys.append(key))
    return keys


def test_every_file_goes_back_under_its_key(tmp_path: Path, given: list[str]) -> None:
    (tmp_path / "runs/a").mkdir(parents=True)
    (tmp_path / "runs/a/results.jtl").write_text("x")
    (tmp_path / "bundle").write_text("y")
    assert objects.restore(tmp_path) == 2
    assert sorted(given) == ["bundle", "runs/a/results.jtl"]


def test_a_directory_that_cannot_be_read_is_not_an_empty_one(
    tmp_path: Path, given: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backup is for its owner only. Copied somewhere else as it is, nobody else can look
    into it, and a search finds nothing there and says nothing."""
    closed = tmp_path / "runs"
    closed.mkdir()
    if os.geteuid() == 0:
        # Root can look into everything, so it is told what others are.
        real = Path.iterdir

        def refuse(self: Path):  # type: ignore[no-untyped-def]
            if self == closed:
                raise PermissionError(self)
            return real(self)

        monkeypatch.setattr(Path, "iterdir", refuse)
    closed.chmod(0)
    try:
        with pytest.raises(PermissionError):
            objects.restore(tmp_path)
    finally:
        closed.chmod(0o700)
    with pytest.raises(FileNotFoundError):
        objects.restore(tmp_path / "nothing")
    assert given == []
