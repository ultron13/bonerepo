"""Object storage, and the signed addresses that keep credentials out of
generators.

A generator runs a user-supplied plan. Handing it a key to the store would put a
durable credential inside that blast radius, so instead the control plane signs
exactly the object it is willing to accept, for exactly as long as it needs to be
accepted.

Which cloud keeps the objects is a setting, `PLIMSOLL_STORAGE`, and this is the
only module that knows there is a choice.
"""

from __future__ import annotations

import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from plimsoll_api.config import get_settings
from plimsoll_api.storage.base import Store, Upload

# One path segment, no traversal, no separators. The agent chooses the name;
# this is what stops the name choosing the location.
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

ARTIFACT_PUT_TTL_SECONDS = 3600
ARTIFACT_GET_TTL_SECONDS = 300


@lru_cache
def get_store() -> Store:
    """Imported when chosen: nobody loads the libraries of two other clouds."""
    settings = get_settings()
    if settings.storage == "azure":
        from plimsoll_api.storage.azure import AzureStore

        return AzureStore(settings)
    if settings.storage == "gcs":
        from plimsoll_api.storage.gcs import GoogleStore

        return GoogleStore(settings)
    from plimsoll_api.storage.s3 import S3Store

    return S3Store(settings)


def bundle_key(run_id: uuid.UUID) -> str:
    return f"runs/{run_id}/bundle.tar.gz"


def artifact_key(run_id: uuid.UUID, ordinal: int, name: str) -> str:
    if not SAFE_NAME.match(name):
        raise ValueError(f"{name!r} is not a valid artifact name.")
    return f"runs/{run_id}/generators/{ordinal}/{name}"


def check_bucket() -> None:
    """Raises unless the store answers for the bucket."""
    get_store().check()


def ensure_bucket() -> None:
    """Creates it where that can be done, and has old artifacts expire."""
    get_store().ensure()


def clear_expired() -> int:
    """For a store that cannot be told to do it by itself."""
    return get_store().clear_expired()


def presign_put(key: str, *, seconds: int = ARTIFACT_PUT_TTL_SECONDS) -> Upload:
    return get_store().presign_put(key, seconds)


def presign_get(key: str, *, seconds: int = ARTIFACT_GET_TTL_SECONDS) -> str:
    return get_store().presign_get(key, seconds)


def presign_get_public(
    key: str, *, seconds: int = ARTIFACT_GET_TTL_SECONDS, filename: str | None = None
) -> str:
    """A download link for someone outside the cluster. Always a download: a file
    a stranger's plan produced is not something to open in a browser."""
    return get_store().presign_get(key, seconds, download_as=filename or "artifact")


def put_bytes(key: str, payload: bytes) -> None:
    get_store().put_bytes(key, payload)


def get_bytes(key: str) -> bytes:
    return get_store().get_bytes(key)


def download_file(key: str, target: Path) -> None:
    get_store().download_file(key, target)


def upload_file(source: Path, key: str) -> None:
    get_store().upload_file(source, key)


def list_prefix(prefix: str) -> list[dict[str, Any]]:
    return get_store().list_prefix(prefix)
