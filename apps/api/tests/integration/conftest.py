"""Integration tests talk to the stack that `make dev` brings up.

The parent conftest sets placeholder connection strings so unit tests can build
the application without any infrastructure. These override them with the
addresses the compose stack publishes on the host.
"""

import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import sqlalchemy as sa

os.environ["PLIMSOLL_DATABASE_URL"] = os.environ.get(
    "PLIMSOLL_TEST_APP_ASYNC_URL",
    "postgresql+asyncpg://plimsoll_app:plimsoll_app_dev@localhost:5432/plimsoll",
)
os.environ["PLIMSOLL_MIGRATION_DATABASE_URL"] = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_ASYNC_URL",
    "postgresql+asyncpg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)
# Matches the compose stack's key: a test calling a service in-process (rather
# than through the running API) decrypts with this key, and a mismatch here
# reads as ciphertext corruption rather than a config problem.
os.environ["PLIMSOLL_CREDENTIAL_KEY"] = os.environ.get(
    "PLIMSOLL_TEST_CREDENTIAL_KEY",
    "ZGV2ZWxvcG1lbnQtb25seS1rZXktMzItYnl0ZXMhISE=",
)
# Also the compose stack's. Tests normally receive their tokens from the API's
# own login endpoint, but an agent token is minted here and presented to the
# running API, so the two processes must sign with the same secret.
os.environ["PLIMSOLL_JWT_SECRET"] = os.environ.get(
    "PLIMSOLL_TEST_JWT_SECRET",
    "development-only-secret-change-me",
)
# SigV4 signs the Host header, so a presigned URL cannot be rewritten after it
# is signed -- it has to be signed for the host that will fetch it. These tests
# run on the host, so they sign against the port compose publishes.
os.environ["PLIMSOLL_S3_ENDPOINT"] = os.environ.get(
    "PLIMSOLL_TEST_S3_URL",
    "http://localhost:9000",
)
# The Git fixture, by the name the stack uses and by the port it publishes.
os.environ.setdefault("PLIMSOLL_GIT_ALLOWED_HOSTS", "script-fixture,localhost")

from plimsoll_api import messaging, storage
from plimsoll_api.config import get_settings
from plimsoll_api.db import session as db_session
from plimsoll_api.security import secrets

# The settings and engine are cached. Drop anything built from the placeholder
# values so a mixed unit-and-integration run still reaches the real database.
get_settings.cache_clear()
db_session.get_engine.cache_clear()
db_session._session_factory.cache_clear()
secrets.get_key_provider.cache_clear()
storage.get_store.cache_clear()


@pytest.fixture(autouse=True)
async def _dispose_pooled_connections() -> AsyncIterator[None]:
    """The engine is cached across tests but each test gets its own event loop.

    Pooled asyncpg connections are bound to the loop that opened them, so a
    connection reused by the next test raises "Event loop is closed". Dropping
    the pool after each test costs a reconnect and removes the coupling.

    The Redis client is cached the same way and was not being dropped, which
    made it the same bug waiting for a test that used it hard enough to reuse
    a pooled connection rather than open a fresh one. One did, eventually, and
    only in a full run -- the coupling is to whichever loop happened to be
    first, so a test passes alone and fails in company.
    """
    yield
    await db_session.get_engine().dispose()
    await messaging.get_bus().client.aclose()


API_URL = os.environ.get("PLIMSOLL_TEST_API_URL", "http://localhost:8000")
ADMIN = {"email": "admin@demo.plimsoll.dev", "password": "plimsoll-demo-password"}
VIEWER = {"email": "viewer@demo.plimsoll.dev", "password": "plimsoll-demo-password"}


def own(temporary: str) -> str:
    """What somebody in these tests chooses in place of the password they were given."""
    return f"{temporary}-own"


# Not tried out: a wrong password counts against the address that all of these come from.
_replaced: set[str] = set()


def sign_in(client: httpx.Client, email: str, password: str) -> httpx.Response:
    """As somebody does who was given this password: the first time, they choose their own."""
    account = {"email": email, "password": own(password) if password in _replaced else password}
    answer = client.post("/api/v1/auth/login", json=account)
    if answer.status_code != 403:
        return answer
    assert answer.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED", answer.text
    _replaced.add(password)
    return client.post("/api/v1/auth/login", json={**account, "newPassword": own(password)})


def _signed_in(account: dict[str, str]) -> Iterator[httpx.Client]:
    """Signing in happens inside the context manager.

    A client is opened implicitly by its first request, and opening it again by
    entering `with` afterwards raises.
    """
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        token = client.post("/api/v1/auth/login", json=account).json()["accessToken"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


@pytest.fixture
def admin_client() -> Iterator[httpx.Client]:
    yield from _signed_in(ADMIN)


@pytest.fixture
def viewer_client() -> Iterator[httpx.Client]:
    yield from _signed_in(VIEWER)


@pytest.fixture
def admin_org(admin_client: httpx.Client) -> uuid.UUID:
    """The signed-in organisation, resolved before the test body runs.

    An async test that called the synchronous client itself would block the
    loop it is running on.
    """
    return uuid.UUID(admin_client.get("/api/v1/auth/me").json()["organizationId"])


@pytest.fixture(scope="session")
def run_events() -> Iterator[uuid.UUID]:
    """A subscription to what runs announce, from before the one below is started. It is
    held for ever, so what it is due stays where it can be read."""
    from tests.integration.test_tenant_isolation import _owner_connection

    webhook = uuid.uuid4()
    for client in _signed_in(ADMIN):
        org = uuid.UUID(client.get("/api/v1/auth/me").json()["organizationId"])
    held, key_ref = secrets.get_key_provider().encrypt(b"held")
    with _owner_connection(org) as connection:
        connection.execute(
            sa.text(
                "INSERT INTO webhook_subscriptions (id, organization_id, url, events, "
                "secret_ciphertext, key_ref, not_before) VALUES (:id, :org, "
                "'https://siem.invalid/x', '{run.completed}', :secret, :ref, 'infinity')"
            ),
            {"id": webhook, "org": org, "secret": held, "ref": key_ref},
        )
    yield webhook
    with _owner_connection(org) as connection:
        connection.execute(
            sa.text("DELETE FROM webhook_subscriptions WHERE id = :id"), {"id": webhook}
        )


@pytest.fixture(scope="session")
def completed_run(run_events: uuid.UUID) -> str:
    """One real run, executed once and reused: it takes about a minute."""
    from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

    with httpx.Client(base_url=API_URL, timeout=30) as client:
        token = client.post("/api/v1/auth/login", json=ADMIN).json()["accessToken"]
        client.headers["Authorization"] = f"Bearer {token}"
        test_id = _short_test(client, seconds=15, users=2)
        run_id = client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
        _await_status(client, run_id, TERMINAL, timeout=300)
        return str(run_id)


FINISHED = {"COMPLETED", "FAILED", "CANCELLED"}


@pytest.fixture(scope="module", autouse=True)
def _nothing_left_running() -> Iterator[None]:
    """A run holds generators until it ends, and the demo's lasts five minutes.

    Left alone, the runs one module started are the capacity the next one does
    not have.
    """
    yield
    for client in _signed_in(ADMIN):
        recent = client.get("/api/v1/runs", params={"limit": 100}).json()["items"]
        waiting = {run["id"] for run in recent if run["status"] not in FINISHED}
        for run_id in waiting:
            client.post(f"/api/v1/runs/{run_id}/cancel")
        deadline = time.monotonic() + 90
        while waiting and time.monotonic() < deadline:
            time.sleep(1)
            waiting = {
                run_id
                for run_id in waiting
                if client.get(f"/api/v1/runs/{run_id}/status").json()["status"] not in FINISHED
            }
