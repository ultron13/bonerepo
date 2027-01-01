"""Puts the files of a backup into the object store, from a tar on standard input. Or, with
`missing`, says how many bytes of them are not there, from a line for each: size, space, name.

restore.sh sends this into the API's container, as backup.sh does with stream-objects.py and
for the same reasons. So it uses only what every version has had. One file at a time is on the
container's disk, and no copy of them all.
"""

import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from plimsoll_api import storage


def there() -> dict[str, int]:
    storage.ensure_bucket()
    return {item["key"]: item["size"] for item in storage.list_prefix("")}


def missing() -> int:
    held = there()
    needed = 0
    for line in sys.stdin:
        size, _, name = line.rstrip("\n").partition(" ")
        if held.get(PurePosixPath(name).as_posix()) != int(size):
            needed += int(size)
    return needed


def restore() -> int:
    """A file never changes once it is written, so one of the same size is the same one."""
    held = there()
    done = 0
    with (
        tempfile.TemporaryDirectory() as scratch,
        tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive,
    ):
        holding = Path(scratch) / "one"
        for entry in archive:
            if entry.isdir():
                continue
            key = PurePosixPath(entry.name).as_posix()
            if not entry.isfile() or key.startswith("/") or ".." in PurePosixPath(key).parts:
                raise SystemExit(f"Refusing what is not a file of a backup: {entry.name!r}")
            if held.get(key) != entry.size:
                content = archive.extractfile(entry)
                assert content is not None
                with holding.open("wb") as copy:
                    while chunk := content.read(1 << 20):
                        copy.write(chunk)
                storage.upload_file(holding, key)
            done += 1
    return done


if sys.argv[1:] == ["missing"]:
    print(missing())
else:
    print(f"{restore()} object(s)")
