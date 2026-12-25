"""Azure Blob Storage, which does not speak S3."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import (
    BlobSasPermissions,
    BlobServiceClient,
    ContentSettings,
    UserDelegationKey,
    generate_blob_sas,
)

from plimsoll_api.config import Settings
from plimsoll_api.storage.base import LONGEST_SECONDS, Upload, disposition, listed

logger = logging.getLogger(__name__)

TIMEOUTS: dict[str, Any] = {"connection_timeout": 5, "read_timeout": 60}
# Longer than any address is usually signed for, so that one key serves many.
KEY_LASTS = timedelta(hours=24)
# Two clocks are never quite the same, and a signature from the future is refused.
SKEW = timedelta(minutes=10)


class AzureStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._container = settings.bucket
        self._url = settings.azure_account_url.rstrip("/")
        self._key = settings.azure_account_key or None
        credential: Any = self._key
        if credential is None:
            # The identity of the pod or the machine. Only then, because looking for
            # one takes a while when there is none.
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        else:
            # The name said apart from the address: an emulator's does not begin with it.
            credential = {"account_name": _account_of(self._url), "account_key": self._key}
        self._service = BlobServiceClient(self._url, credential=credential, **TIMEOUTS)
        self._account = _account_of(self._url)
        self._delegated: tuple[datetime, UserDelegationKey] | None = None
        self._lock = threading.Lock()

    @property
    def _objects(self) -> Any:
        return self._service.get_container_client(self._container)

    def check(self) -> None:
        try:
            self._objects.get_container_properties()
        except ResourceNotFoundError:
            self.ensure()

    def ensure(self) -> None:
        try:
            self._objects.create_container()
        except ResourceExistsError:
            pass
        except AzureError as exc:
            logger.warning("could not create the container %s: %s", self._container, exc)

    def clear_expired(self) -> int:
        """Azure expires blobs by a policy on the whole account, which is not ours to
        write. So this is the one store that is gone through and cleared."""
        days = self._settings.artifact_retention_days
        if days <= 0:
            return 0
        before = datetime.now(UTC) - timedelta(days=days)
        removed = 0
        for blob in self._objects.list_blobs(name_starts_with="runs/"):
            if blob.last_modified < before:
                self._objects.delete_blob(blob.name)
                removed += 1
        return removed

    def _delegation_key(self, until: datetime) -> UserDelegationKey:
        """Signs in place of the account's key, for an identity that has none. It
        needs a role with generateUserDelegationKey: Storage Blob Data Contributor
        has it, and is what reading and writing take."""
        with self._lock:
            if self._delegated is None or self._delegated[0] < until:
                now = datetime.now(UTC)
                expires = min(
                    max(until, now + KEY_LASTS), now + timedelta(seconds=LONGEST_SECONDS) - SKEW
                )
                key = self._service.get_user_delegation_key(now - SKEW, expires)
                self._delegated = (expires, key)
            return self._delegated[1]

    def _signed(self, key: str, seconds: int, **allowed: Any) -> str:
        longest = LONGEST_SECONDS - 2 * SKEW.total_seconds()
        until = datetime.now(UTC) + timedelta(seconds=min(seconds, longest))
        signing: dict[str, Any] = (
            {"account_key": self._key}
            if self._key
            else {"user_delegation_key": self._delegation_key(until)}
        )
        signature = generate_blob_sas(
            account_name=self._account,
            container_name=self._container,
            blob_name=key,
            expiry=until,
            **allowed,
            **signing,
        )
        return f"{self._url}/{self._container}/{quote(key)}?{signature}"

    def presign_put(self, key: str, seconds: int) -> Upload:
        url = self._signed(key, seconds, permission=BlobSasPermissions(create=True, write=True))
        # Azure has several kinds of blob, and refuses one that does not say which.
        return Upload(url, {"x-ms-blob-type": "BlockBlob"})

    def presign_get(self, key: str, seconds: int, download_as: str | None = None) -> str:
        said = {} if download_as is None else {"content_disposition": disposition(download_as)}
        return self._signed(key, seconds, permission=BlobSasPermissions(read=True), **said)

    def put_bytes(self, key: str, payload: bytes) -> None:
        self._objects.upload_blob(key, payload, overwrite=True)

    def get_bytes(self, key: str) -> bytes:
        body: bytes = self._objects.download_blob(key).readall()
        return body

    def download_file(self, key: str, target: Path) -> None:
        with target.open("wb") as handle:
            self._objects.download_blob(key).readinto(handle)

    def upload_file(self, source: Path, key: str) -> None:
        kind = ContentSettings(content_type="application/octet-stream")
        with source.open("rb") as handle:
            self._objects.upload_blob(key, handle, overwrite=True, content_settings=kind)

    def list_prefix(self, prefix: str) -> list[dict[str, Any]]:
        return [
            listed(blob.name, blob.size, blob.last_modified)
            for blob in self._objects.list_blobs(name_starts_with=prefix)
        ]


def _account_of(url: str) -> str:
    """https://<account>.blob.core.windows.net, or an emulator's http://host/<account>."""
    parts = urlsplit(url)
    return parts.path.strip("/") or (parts.hostname or "").split(".")[0]
