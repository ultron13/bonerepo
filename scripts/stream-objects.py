"""Every file in the object store, as one tar on standard output. Or, with `size`, how many
bytes they are.

backup.sh sends this into the API's container, because the application is the one program that
is certain to speak to whatever store is behind it. It is sent and not called there: before an
upgrade that container is still of the version before. So it uses only what every version has
had, `list_prefix` and `download_file`.

One file at a time is on the container's disk, and no copy of them all.
"""

import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from plimsoll_api import storage


def size() -> int:
    return sum(item["size"] for item in storage.list_prefix(""))


def stream() -> int:
    sent = 0
    with (
        tempfile.TemporaryDirectory() as scratch,
        tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive,
    ):
        holding = Path(scratch) / "one"
        for item in storage.list_prefix(""):
            key = item["key"]
            if PurePosixPath(key).is_absolute() or ".." in PurePosixPath(key).parts:
                raise SystemExit(f"Refusing a key that leaves the directory: {key!r}")
            try:
                storage.download_file(key, holding)
            except Exception:
                # Past its retention, and cleared since the list was made. Anything else is
                # there still, and then the backup is not whole.
                if any(still["key"] == key for still in storage.list_prefix(key)):
                    raise
                continue
            entry = tarfile.TarInfo(key)
            entry.size = holding.stat().st_size
            entry.mode = 0o600
            entry.mtime = int(item["lastModified"].timestamp())
            with holding.open("rb") as content:
                archive.addfile(entry, content)
            sent += 1
    return sent


if sys.argv[1:] == ["size"]:
    print(size())
else:
    print(f"{stream()} object(s)", file=sys.stderr)
