"""Nobody waits for somebody else's server with a database connection in their hand.

There are few of them, for all organisations together. One identity provider that had stopped
answering, and enough people who tried to sign in there, kept every one: nobody else could do
anything, and it took no account to be one of those people."""

import json
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.requests import Request
from starlette.responses import Response

from plimsoll_api.db.session import get_engine
from plimsoll_api.errors import PlimsollError
from plimsoll_api.messaging import get_bus
from plimsoll_api.routers import identity, webhooks
from plimsoll_api.routers import oidc as sso
from plimsoll_api.security import oidc
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.security.webhooks import WebhookRefused
from plimsoll_api.services import security_events
from plimsoll_contracts.identity import IdentityProviderInput
from plimsoll_contracts.webhooks import WebhookInput
from tests.integration.test_sso import _slug, configured  # noqa: F401

pytestmark = pytest.mark.integration


def _held() -> int:
    pool: Any = get_engine().pool
    return int(pool.checkedout())


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many connections were out each time somebody else was asked."""
    seen: list[int] = []

    def asking(refused: Exception) -> Callable[..., Any]:
        async def ask(*_: Any, **__: Any) -> Any:
            seen.append(_held())
            raise refused

        return ask

    silent = oidc.OidcError("no answer")
    for name in ("described", "exchange_code", "prove"):
        monkeypatch.setattr(oidc, name, asking(silent))

    def resolve(*_: Any, **__: Any) -> Any:
        seen.append(_held())
        raise WebhookRefused("no such host")

    monkeypatch.setattr(webhooks, "resolved_targets", resolve)
    return seen


def _request(cookies: str = "") -> Request:
    headers = [(b"cookie", cookies.encode())] if cookies else []
    return Request({"type": "http", "headers": headers, "client": (f"t-{uuid.uuid4()}", 1)})


async def test_beginning_a_sign_in(
    admin_client: httpx.Client,
    configured: dict[str, str],  # noqa: F811
    held: list[int],
) -> None:
    with pytest.raises(PlimsollError, match="no answer"):
        await sso.start(_slug(admin_client), _request())
    assert held == [0]


async def test_finishing_a_sign_in(
    configured: dict[str, str],  # noqa: F811
    held: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def flow() -> str:
        state = uuid.uuid4().hex
        said = {"organizationId": configured["org"], "nonce": "n", "verifier": "v"}
        await get_bus().client.set(sso.FLOW_PREFIX + state, json.dumps(said), ex=60)
        return state

    async def finish() -> None:
        state = await flow()
        request = _request(f"{sso._cookie_of(state)}={state}")
        with pytest.raises(PlimsollError, match="no answer"):
            await sso.callback(request, Response(), state=state, code="c", error=None)
        # That it was refused is written afterwards, with a connection of its own.
        await security_events.finish()

    await finish()

    async def described(*_: Any) -> Any:
        held.append(_held())
        return SimpleNamespace()

    monkeypatch.setattr(oidc, "described", described)
    await finish()
    assert held == [0, 0, 0]


async def test_setting_a_provider_and_a_webhook(admin_org: uuid.UUID, held: list[int]) -> None:
    admin = AccessClaims(user_id=uuid.uuid4(), organization_id=admin_org, role="ORG_ADMIN")
    provider = IdentityProviderInput.model_validate(
        {
            "issuer": "https://login.example",
            "clientId": "c",
            "clientSecret": "s",
            "allowedDomains": ["example.com"],
        }
    )
    with pytest.raises(PlimsollError, match="no answer"):
        await identity.configure(provider, admin)
    hook = WebhookInput.model_validate({"url": "https://hook.example", "events": ["run.completed"]})
    with pytest.raises(PlimsollError, match="no such host"):
        await webhooks.create_webhook(hook, admin)
    assert held == [0, 0]
