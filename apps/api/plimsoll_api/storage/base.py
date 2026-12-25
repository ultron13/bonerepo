"""What a store has to be able to do."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

# None of the three signs for longer. A test longer than this has fetched its plan
# long before.
LONGEST_SECONDS = 604_800


@dataclass(frozen=True)
class Upload:
    """Where to send one object, and what the store wants said with it."""

    url: str
    headers: dict[str, str] = field(default_factory=dict)


class Store(Protocol):
    def check(self) -> None:
        """Raises unless the bucket is there and may be used."""

    def ensure(self) -> None: ...

    def clear_expired(self) -> int:
        """Nothing, where the store expires objects by itself."""

    def presign_put(self, key: str, seconds: int) -> Upload: ...

    def presign_get(self, key: str, seconds: int, download_as: str | None = None) -> str:
        """With `download_as`, for somebody outside: at the store's public address."""

    def put_bytes(self, key: str, payload: bytes) -> None: ...

    def get_bytes(self, key: str) -> bytes: ...

    def download_file(self, key: str, target: Path) -> None: ...

    def upload_file(self, source: Path, key: str) -> None: ...

    def list_prefix(self, prefix: str) -> list[dict[str, Any]]: ...


def listed(key: str, size: int, modified: datetime) -> dict[str, Any]:
    return {"key": key, "name": key.rsplit("/", 1)[-1], "size": size, "lastModified": modified}


def disposition(filename: str) -> str:
    return f'attachment; filename="{filename}"'
