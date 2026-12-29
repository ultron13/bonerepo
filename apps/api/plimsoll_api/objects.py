"""Copy the bucket out to a directory, or back.

Backup and restore need to move artifacts through whatever store a deployment
uses, S3 or Azure or Google, and the one tool certain to be able to talk to it is the
application itself.

    python -m plimsoll_api.objects export /tmp/objects
    python -m plimsoll_api.objects import /tmp/objects
"""

from __future__ import annotations

import sys
from pathlib import Path

from plimsoll_api import storage


def export(directory: Path) -> int:
    copied = 0
    for item in storage.list_prefix(""):
        target = (directory / item["key"]).resolve()
        if not target.is_relative_to(directory.resolve()):
            raise SystemExit(f"Refusing a key that leaves the directory: {item['key']!r}")
        # Artifacts never change once written, so one of the right size is the
        # right one, and an interrupted copy resumes.
        if not target.exists() or target.stat().st_size != item["size"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            storage.download_file(item["key"], target)
        copied += 1
    return copied


def restore(directory: Path) -> int:
    # Said, and not taken for an empty one: a search looks past what it may not open.
    for folder in (directory, *(path for path in directory.rglob("*") if path.is_dir())):
        next(folder.iterdir(), None)
    storage.ensure_bucket()
    files = [path for path in sorted(directory.rglob("*")) if path.is_file()]
    for path in files:
        storage.upload_file(path, path.relative_to(directory).as_posix())
    return len(files)


def main(arguments: list[str]) -> int:
    actions = {"export": export, "import": restore}
    if len(arguments) != 2 or arguments[0] not in actions:
        print(__doc__, file=sys.stderr)
        return 2
    print(f"{actions[arguments[0]](Path(arguments[1]))} object(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
