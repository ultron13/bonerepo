"""Signing in with Entra ID, Okta and Google, as far as their documentation goes.

The whole way through this deployment's own routes: configured, started, finished, and a
session at the end. The provider is a stand-in (`tests/providers.py`), so the API runs in
this process, where a request to Microsoft can be answered by it.
"""

import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from plimsoll_api.main import app
from tests.integration.test_project_reach import _as_owner
from tests.providers import CLIENT_ID, SECRET, Entra, EntraV1, Google, Okta, Provider

pytestmark = pytest.mark.integration

DOMAIN = "providers.example.com"
ENGINEERS = "8f14e45f-ceea-467f-a8b2-1c9d7a3e55aa"
SignIn = Callable[[Provider], Awaitable[httpx.Response]]


def _somebody() -> dict[str, Any]:
    return {"name": "Sam Patel", "email": f"sam-{uuid.uuid4().hex[:8]}@{DOMAIN}"}


@pytest.fixture
def admin(admin_client: httpx.Client) -> Iterator[httpx.Client]:
    """In the stack, for what is not about a provider."""
    org = admin_client.get("/api/v1/auth/me").json()["organizationId"]
    group = admin_client.post(
        "/api/v1/organization-groups", json={"group": ENGINEERS, "role": "TESTER"}
    ).json()["id"]
    yield admin_client
    admin_client.delete(f"/api/v1/organization-groups/{group}")
    admin_client.delete("/api/v1/identity-provider")
    _as_owner(org, "DELETE FROM users WHERE email LIKE :of", of=f"%@{DOMAIN}")


@pytest.fixture
def signs_in(admin: httpx.Client, monkeypatch: pytest.MonkeyPatch) -> SignIn:
    async def go(provider: Provider) -> httpx.Response:
        provider.installed(monkeypatch)
        async with httpx.AsyncClient(
            # As in production, where a cookie is sent over nothing else.
            transport=httpx.ASGITransport(app=app),
            base_url="https://plimsoll.example",
            timeout=30,
        ) as browser:
            configured = await browser.put(
                "/api/v1/identity-provider",
                headers={"Authorization": admin.headers["Authorization"]},
                json={
                    "issuer": provider.issuer,
                    "clientId": CLIENT_ID,
                    "clientSecret": SECRET,
                    "allowedDomains": [DOMAIN],
                },
            )
            assert configured.status_code == 200, configured.text
            started = await browser.get(urlsplit(configured.json()["startUrl"]).path)
            assert started.status_code == 302, started.text
            back = provider.authorize(started.headers["location"])
            finished = await browser.get("/api/v1/auth/oidc/callback", params=back)
            if finished.status_code != 302:
                return finished
            token = (await browser.post("/api/v1/auth/refresh")).json()["accessToken"]
            return await browser.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
            )

    return go


@pytest.mark.parametrize("kind", [Entra, EntraV1, Okta])
async def test_somebody_signs_in_and_their_group_gives_a_role(
    signs_in: SignIn, kind: type[Provider]
) -> None:
    who = _somebody()
    me = await signs_in(kind(**who, groups=[ENGINEERS, str(uuid.uuid4())]))
    assert me.status_code == 200, me.text
    assert (me.json()["email"], me.json()["name"]) == (who["email"], "Sam Patel")
    assert me.json()["orgRole"] == "TESTER"


async def test_what_entra_needs_is_said_when_it_is_missing(signs_in: SignIn) -> None:
    refused = await signs_in(Entra(**_somebody(), optional_claims=False))
    assert refused.status_code == 401
    assert "optional claims email and xms_edov" in refused.text
    # Not proven by that tenant: another tenant can write any address into its directory.
    refused = await signs_in(Entra(**_somebody(), edov=False))
    assert refused.status_code == 401 and "has not verified" in refused.text


async def test_too_many_groups_at_entra_take_nothing(signs_in: SignIn) -> None:
    provider = Entra(**_somebody(), groups=[ENGINEERS])
    assert (await signs_in(provider)).json()["orgRole"] == "TESTER"
    provider.person["groups"] = [ENGINEERS, *(str(uuid.uuid4()) for _ in range(200))]
    assert (await signs_in(provider)).json()["orgRole"] == "TESTER"
    # In none any more, and then there is no claim at all.
    provider.person["groups"] = []
    assert (await signs_in(provider)).json()["orgRole"] == "VIEWER"
    # What Graph would say is never asked: it has no word on whether an address is proven.
    assert not [url for url in provider.asked if "graph" in url]


@pytest.mark.parametrize("thin", [False, True])
async def test_okta_says_the_rest_when_it_is_asked(signs_in: SignIn, thin: bool) -> None:
    who = _somebody()
    provider = Okta(**who, groups=["Everyone", ENGINEERS], thin=thin)
    me = await signs_in(provider)
    assert me.status_code == 200, me.text
    assert (me.json()["name"], me.json()["orgRole"]) == ("Sam Patel", "TESTER")


async def test_an_address_that_okta_did_not_verify(signs_in: SignIn) -> None:
    refused = await signs_in(Okta(**_somebody(), verified=False))
    assert refused.status_code == 401 and "has not verified" in refused.text


async def test_okta_answering_half_takes_nothing(signs_in: SignIn) -> None:
    """The groups are missing from a thin token, and `/userinfo` is where they are."""
    provider = Okta(**_somebody(), groups=[ENGINEERS])
    assert (await signs_in(provider)).json()["orgRole"] == "TESTER"
    provider.userinfo_is_down = True
    refused = await signs_in(provider)
    # Without its word on the address nobody comes in, and nothing is changed by trying.
    assert refused.status_code == 401
    provider.userinfo_is_down = False
    assert (await signs_in(provider)).json()["orgRole"] == "TESTER"


@pytest.mark.parametrize("short", [False, True])
async def test_an_organisation_at_google(signs_in: SignIn, short: bool) -> None:
    me = await signs_in(Google(**_somebody(), hd=DOMAIN, short_issuer=short))
    assert me.status_code == 200, me.text
    # It sends no groups. A role is given by hand, or to everybody.
    assert me.json()["orgRole"] == "VIEWER"


async def test_a_private_google_account_with_a_company_s_address(signs_in: SignIn) -> None:
    """Anybody can make one with the address they have at work, and keep it when they leave.
    Google verified the address once, and says that this is no proof today."""
    refused = await signs_in(Google(**_somebody()))
    assert refused.status_code == 401
    assert "Google Workspace" in refused.text
