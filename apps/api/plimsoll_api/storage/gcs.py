"""Google Cloud Storage, by its own interface.

It can also be reached as if it were S3, with keys made for that. This needs none:
the pod's own identity both reads and signs.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

import google.auth
import google.auth.transport.requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from google.api_core.exceptions import GoogleAPICallError
from google.auth.credentials import AnonymousCredentials, Signing
from google.cloud import storage

from plimsoll_api.config import Settings
from plimsoll_api.storage.base import LONGEST_SECONDS, Upload, disposition, listed

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
TIMEOUT = (5, 60)


class _ForAnEmulator(AnonymousCredentials, Signing):
    """Signs with a key that nobody checks, and never asks Google for anything."""

    signer_email = "emulator@localhost"

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]
        self._private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    @property
    def signer(self) -> None:
        return None

    def sign_bytes(self, message: bytes) -> bytes:
        return self._private.sign(message, padding.PKCS1v15(), hashes.SHA256())


class GoogleStore:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @cached_property
    def _credentials(self) -> Any:
        if self._settings.gcs_endpoint and self._settings.is_development:
            return _ForAnEmulator()
        found, _ = google.auth.default(scopes=SCOPES)
        return found

    @cached_property
    def _bucket(self) -> Any:
        endpoint = self._settings.gcs_endpoint
        client = storage.Client(
            # Only needed to create buckets, which this does not do.
            project="plimsoll",
            credentials=self._credentials,
            client_options={"api_endpoint": endpoint} if endpoint else None,
        )
        return client.bucket(self._settings.bucket)

    def check(self) -> None:
        # Listing is allowed by the same role as reading and writing. Asking about
        # the bucket itself takes another one.
        next(iter(self._bucket.list_blobs(max_results=1, timeout=TIMEOUT)), None)

    def ensure(self) -> None:
        """Never creates it. Where a bucket is kept is decided once, when it is made,
        and results may not be allowed to leave a country."""
        days = self._settings.artifact_retention_days
        if days <= 0:
            return
        try:
            self._bucket.reload(timeout=TIMEOUT)
            rules = list(self._bucket.lifecycle_rules)
            if any(rule["action"]["type"] == "Delete" for rule in rules):
                # Theirs, or this one from the last time.
                return
            self._bucket.add_lifecycle_delete_rule(age=days)
            self._bucket.patch(timeout=TIMEOUT)
        except GoogleAPICallError as exc:
            logger.warning(
                "could not set an expiry rule on %s, so artifacts are kept until you do: %s",
                self._settings.bucket,
                exc.message,
            )

    def clear_expired(self) -> int:
        return 0

    def _signed(self, key: str, seconds: int, method: str, **said: Any) -> str:
        credentials, how = self._credentials, {}
        if not isinstance(credentials, Signing):
            # An identity without a key of its own has Google sign for it, which takes
            # the role Service Account Token Creator, on itself.
            if not credentials.valid:
                credentials.refresh(google.auth.transport.requests.Request())
            how = {
                "service_account_email": credentials.service_account_email,
                "access_token": credentials.token,
            }
        url: str = self._bucket.blob(key).generate_signed_url(
            version="v4",
            expiration=timedelta(seconds=min(seconds, LONGEST_SECONDS)),
            method=method,
            **how,
            **said,
        )
        return url

    def presign_put(self, key: str, seconds: int) -> Upload:
        return Upload(self._signed(key, seconds, "PUT"))

    def presign_get(self, key: str, seconds: int, download_as: str | None = None) -> str:
        said = {} if download_as is None else {"response_disposition": disposition(download_as)}
        return self._signed(key, seconds, "GET", **said)

    def put_bytes(self, key: str, payload: bytes) -> None:
        self._bucket.blob(key).upload_from_string(
            payload, content_type="application/octet-stream", timeout=TIMEOUT
        )

    def get_bytes(self, key: str) -> bytes:
        body: bytes = self._bucket.blob(key).download_as_bytes(timeout=TIMEOUT)
        return body

    def download_file(self, key: str, target: Path) -> None:
        self._bucket.blob(key).download_to_filename(str(target), timeout=TIMEOUT)

    def upload_file(self, source: Path, key: str) -> None:
        self._bucket.blob(key).upload_from_filename(str(source), timeout=TIMEOUT)

    def list_prefix(self, prefix: str) -> list[dict[str, Any]]:
        return [
            listed(blob.name, blob.size, blob.updated)
            for blob in self._bucket.list_blobs(prefix=prefix, timeout=TIMEOUT)
        ]
