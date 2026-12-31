"""Somebody is who the provider says, and not whoever has their address."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.security.oidc import Identity, OidcError
from plimsoll_api.services import oidc
from tests.integration.test_group_roles import Provider, Somebody, _id
from tests.integration.test_project_members import People, people  # noqa: F401
from tests.integration.test_project_reach import _as_owner
from tests.integration.test_sso import _sign_in, configured  # noqa: F401
from tests.integration.test_users_api import _drop_org, _make_org_with_one_admin

pytestmark = pytest.mark.integration


def _comes(start_url: str, email: str, subject: str) -> httpx.Response:
    return _sign_in(start_url, plimsoll_email=email, plimsoll_sub=subject)


def _user(people: People, email: str) -> dict[str, Any]:  # noqa: F811
    listed = people.admin.get("/api/v1/users").json()["items"]
    return dict(next(it for it in listed if it["email"] == email))


def test_an_address_that_somebody_new_has_does_not_open_the_old_account(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    who = Somebody(configured["startUrl"], "sam")
    start, email = configured["startUrl"], who.email
    assert _comes(start, email, f"old-{email}").status_code == 302
    account = _user(people, email)
    assert account["otherAt"] is None
    people.admin.patch(f"/api/v1/users/{account['id']}", json={"orgRole": "PERFORMANCE_ENGINEER"})

    refused = _comes(start, email, f"new-{email}")
    assert refused.status_code == 401 and "Ask an administrator" in refused.text
    assert "plimsoll_refresh" not in refused.cookies
    assert _user(people, email)["otherAt"] is not None
    said = people.admin.get("/api/v1/audit-logs", params={"action": "auth.sso_another_person"})
    assert said.json()["items"][0]["entityId"] == account["id"]
    # Whose it is still gets in, and nothing was changed for them.
    assert _comes(start, email, f"old-{email}").status_code == 302

    done = people.admin.post(f"/api/v1/users/{account['id']}/somebody-new")
    assert done.status_code == 200, done.text
    assert (done.json()["status"], done.json()["otherAt"]) == ("SUSPENDED", None)
    assert done.json()["email"].startswith("former-")
    assert _comes(start, email, f"new-{email}").status_code == 302
    new = _user(people, email)
    assert new["id"] != account["id"] and new["orgRole"] == "VIEWER"
    # The one before is known, and does not get in with whatever address they have now.
    gone = _comes(start, f"moved-{email}", f"old-{email}")
    assert gone.status_code == 401 and "not active" in gone.text


def test_who_is_known_by_their_address_once_more_is_written_down(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    """After a new client id nobody is asked. So there has to be something to look at."""
    email = Somebody(configured["startUrl"], "ada").email
    assert _comes(configured["startUrl"], email, f"old-{email}").status_code == 302
    account = _user(people, email)["id"]

    now = people.admin.get("/api/v1/identity-provider").json()
    asked = {key: now[key] for key in ("issuer", "groupsClaim", "adminGroup", "allowedDomains")}
    another = {**asked, "clientId": "another", "clientSecret": "a-client-secret"}
    people.admin.put("/api/v1/identity-provider", json=another).raise_for_status()
    for _ in range(2):
        assert _comes(configured["startUrl"], email, f"new-{email}").status_code == 302

    trail = people.admin.get("/api/v1/audit-logs", params={"action": "auth.sso_known_anew"})
    said = [it["metadata"] for it in trail.json()["items"] if it["entityId"] == account]
    assert said == [{"before": f"old-{email}", "after": f"new-{email}"}]


def test_an_account_that_was_made_anew_at_the_provider(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    start, email = configured["startUrl"], Somebody(configured["startUrl"]).email
    _comes(start, email, f"a-{email}")
    path = f"/api/v1/users/{_id(people, email)}/same-person"
    # Nobody came yet.
    assert people.admin.post(path).status_code == 409
    assert _comes(start, email, f"b-{email}").status_code == 401
    assert people.admin.post(path).json()["otherAt"] is None
    assert _comes(start, email, f"b-{email}").status_code == 302
    assert _comes(start, email, f"a-{email}").status_code == 401


def test_somebody_whose_address_changes_stays_who_they_are(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    start, email = configured["startUrl"], Somebody(configured["startUrl"], "maiden").email
    married, subject = f"married-{email}", f"s-{email}"
    _comes(start, email, subject)
    account = _user(people, email)["id"]
    assert _comes(start, married.upper(), subject).status_code == 302
    assert _user(people, married)["id"] == account
    [said] = [
        it["metadata"]
        for it in people.admin.get(
            "/api/v1/audit-logs", params={"action": "user.address_changed"}
        ).json()["items"]
        if it["entityId"] == account
    ]
    assert said == {"before": email, "after": married}
    # The old address is free, and is somebody else.
    assert _comes(start, email, f"t-{email}").status_code == 302
    assert _user(people, email)["id"] != account
    # To an address that is taken they keep the one they had, and still get in.
    assert _comes(start, email, subject).status_code == 302
    assert _user(people, married)["id"] == account


def test_only_an_administrator_says_who_it_is(people: People) -> None:  # noqa: F811
    _, _, client = people.one("PERFORMANCE_ENGINEER")
    for what in ("same-person", "somebody-new"):
        path = f"/api/v1/users/{uuid.uuid4()}/{what}"
        assert client.post(path).status_code == 403
        assert people.admin.post(path).status_code == 404


class Known(Provider):
    client_id = "one"


class OtherApplication(Provider):
    client_id = "two"


async def test_another_application_and_a_moment_shared() -> None:
    org, _ = _make_org_with_one_admin()
    email = f"both-{org.hex[:8]}@alone.example"

    async def comes(subject: str, provider: Any = Known) -> uuid.UUID:
        async with session_for_org(org, EVERYTHING) as session:
            identity = Identity(subject, email, "Both", [])
            return (
                await oidc.sign_in(session, org_id=org, identity=identity, provider=provider)
            ).user_id

    try:
        # Two tabs at the very first time: one account, whichever of them gets it.
        both = await asyncio.gather(comes("s"), comes("s"), return_exceptions=True)
        assert any(isinstance(it, uuid.UUID) for it in both), both
        assert all(isinstance(it, uuid.UUID | OidcError) for it in both), both
        account = await comes("s")
        with pytest.raises(oidc.AnotherPerson):
            await comes("s-of-two")
        # Entra ID gives everybody another id for each application. That is not a stranger.
        assert await comes("s-of-two", OtherApplication) == account
        assert await comes("s-of-two", OtherApplication) == account
        # Others give the same id in all of them. Whoever has come by the new one is known in
        # it, and their address opens nothing for somebody else any more.
        assert await comes("s-of-two", Known) == account
        with pytest.raises(oidc.AnotherPerson):
            await comes("somebody-new", Known)
        assert await comes("s-of-two", OtherApplication) == account
        with pytest.raises(oidc.AnotherPerson):
            await comes("s", OtherApplication)
        async with session_for_org(org, EVERYTHING) as session:
            assert await session.scalar(sa.text("SELECT count(*) FROM user_identities")) == 1
    finally:
        _drop_org(org)


def test_the_id_is_not_known_yet(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    """Somebody who was invited, or whom the audit log no longer has at the upgrade."""
    start, email = configured["startUrl"], Somebody(configured["startUrl"]).email
    invited = people.admin.post(
        "/api/v1/users", json={"email": email, "name": "Sam", "orgRole": "TESTER"}
    ).json()
    assert _comes(start, email, f"s-{email}").status_code == 302
    assert _comes(start, email, f"t-{email}").status_code == 401
    _as_owner(
        configured["org"], "DELETE FROM user_identities WHERE user_id = :id", id=invited["id"]
    )
    assert _comes(start, email, f"t-{email}").status_code == 302
    assert _user(people, email)["id"] == invited["id"]
