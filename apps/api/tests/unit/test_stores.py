"""What differs between the clouds, without being in one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import google.auth
import pytest
from azure.storage.blob import BlobServiceClient, UserDelegationKey
from google.auth import compute_engine
from google.auth.credentials import Signing

from plimsoll_api.config import Settings
from plimsoll_api.storage.azure import AzureStore
from plimsoll_api.storage.gcs import GoogleStore
from plimsoll_api.storage.s3 import S3Store

ACCOUNT = "https://plim.blob.core.windows.net"


def _settings(**given: Any) -> Settings:
    basics = {
        "database_url": "x", "redis_url": "x", "jwt_secret": "x", "credential_key": "x",
        "environment": "development", "s3_endpoint": "", "s3_access_key": "", "s3_secret_key": "",
    }  # fmt: skip
    return Settings(**{**basics, **given})


def _asked(url: str) -> dict[str, str]:
    return {key: value for key, [value] in parse_qs(urlsplit(url).query).items()}


# ---- Azure


@pytest.fixture
def azure(monkeypatch: pytest.MonkeyPatch) -> tuple[AzureStore, list[tuple[datetime, datetime]]]:
    """An identity with no key, as a pod has."""
    asked: list[tuple[datetime, datetime]] = []

    def delegate(_: Any, start: datetime, expiry: datetime) -> UserDelegationKey:
        asked.append((start, expiry))
        key = UserDelegationKey()  # type: ignore[no-untyped-call]
        key.signed_oid, key.signed_tid, key.signed_service, key.signed_version = "o", "t", "b", "v"
        key.signed_start, key.signed_expiry = start.isoformat(), expiry.isoformat()
        key.value = "c2VjcmV0"
        return key

    monkeypatch.setattr(BlobServiceClient, "get_user_delegation_key", delegate)
    return AzureStore(_settings(storage="azure", azure_account_url=ACCOUNT)), asked


def test_azure_signs_without_the_account_s_key(azure: Any) -> None:
    store, asked = azure
    upload = store.presign_put("runs/a/results.jtl", 3600)
    assert upload.headers == {"x-ms-blob-type": "BlockBlob"}
    assert upload.url.startswith(f"{ACCOUNT}/plimsoll-artifacts/runs/a/results.jtl?")
    said = _asked(upload.url)
    assert (said["sp"], said["skoid"], said["sr"]) == ("cw", "o", "b")
    assert _asked(store.presign_get("runs/a/results.jtl", 60))["sp"] == "r"
    assert len(asked) == 1, "one key signs many"


def test_azure_asks_again_when_a_key_would_run_out_first(azure: Any) -> None:
    store, asked = azure
    store.presign_put("a", 60)
    url = store.presign_get("a", 60 * 60 * 24 * 30)
    assert len(asked) == 2
    start, expiry = asked[-1]
    # Azure refuses one for longer, and an address outliving its key is dead early.
    assert expiry - start <= timedelta(days=7)
    assert datetime.fromisoformat(_asked(url)["se"]) <= expiry


def test_azure_clears_what_is_old_and_nothing_else(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    blobs = [
        SimpleNamespace(name="runs/old", last_modified=now - timedelta(days=91)),
        SimpleNamespace(name="runs/new", last_modified=now - timedelta(days=89)),
    ]
    gone: list[str] = []
    container = SimpleNamespace(
        list_blobs=lambda name_starts_with: iter(blobs), delete_blob=gone.append
    )
    monkeypatch.setattr(AzureStore, "_objects", container)
    kept = {"storage": "azure", "azure_account_url": ACCOUNT}
    assert AzureStore(_settings(**kept)).clear_expired() == 1
    assert gone == ["runs/old"]
    assert AzureStore(_settings(**kept, artifact_retention_days=0)).clear_expired() == 0


# ---- Google


def test_google_signs_for_a_pod_that_has_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    class Pod(compute_engine.Credentials):
        """An identity from the metadata server: a token, and nothing to sign with."""

        service_account_email = "plimsoll@project.iam.gserviceaccount.com"

        def refresh(self, request: Any) -> None:
            self.token, self.expiry = "a-token", None

    assert not issubclass(Pod, Signing)
    pod = Pod(universe_domain="googleapis.com")  # type: ignore[no-untyped-call]
    monkeypatch.setattr(google.auth, "default", lambda scopes: (pod, "project"))
    seen: dict[str, Any] = {}

    def remote(message: bytes, access_token: str, service_account_email: str, *_: Any) -> str:
        seen.update(token=access_token, email=service_account_email)
        return "c2lnbmF0dXJl"

    monkeypatch.setattr("google.cloud.storage._signing._sign_message", remote)
    store = GoogleStore(_settings(storage="gcs", storage_bucket="ours"))
    url = store.presign_put("runs/a/results.jtl", 60 * 60 * 24 * 30).url
    assert url.startswith("https://storage.googleapis.com/ours/runs/a/results.jtl?")
    said = _asked(url)
    assert said["X-Goog-Expires"] == "604800", "Google signs for a week at most"
    assert said["X-Goog-Credential"].startswith("plimsoll@project")
    assert seen == {"token": "a-token", "email": "plimsoll@project.iam.gserviceaccount.com"}


# ---- Amazon


def test_amazon_needs_no_address_and_no_keys() -> None:
    store = S3Store(_settings(s3_region="eu-west-1", environment="development"))
    assert store.client.meta.endpoint_url == "https://s3.eu-west-1.amazonaws.com"


# ---- the setting


def test_the_choice_has_to_be_complete() -> None:
    with pytest.raises(ValueError, match="AZURE_ACCOUNT_URL"):
        _settings(storage="azure")
    with pytest.raises(ValueError, match="or neither"):
        _settings(s3_access_key="only-one")
    with pytest.raises(ValueError):
        _settings(storage="dropbox")


def test_the_older_name_of_the_bucket_still_works() -> None:
    assert _settings(s3_bucket="older").bucket == "older"
    assert _settings(s3_bucket="older", storage_bucket="newer").bucket == "newer"
