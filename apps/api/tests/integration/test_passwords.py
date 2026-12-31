"""Choosing a password, changing it, and what happens when it is forgotten."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.new_password import new_password
from tests.integration.conftest import ADMIN, API_URL, sign_in
from tests.integration.test_auth_throttle import _clean_counters  # noqa: F401 - after every test
from tests.integration.test_users_api import _drop_org, _invite, _make_org_with_one_admin

pytestmark = pytest.mark.integration

MINE = "a password of my own"


def _login(
    client: httpx.Client,
    email: str,
    password: str,
    new: str | None = None,
    into: str | None = None,
) -> Any:
    body = {"email": email, "password": password, "newPassword": new, "organization": into}
    return client.post("/api/v1/auth/login", json=body)


def _read(client: httpx.Client, path: str, **headers: str) -> Any:
    return client.get(path, headers=headers).json()


@pytest.fixture
def browser() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        yield client


@contextmanager
def _in(email: str, password: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        answer = sign_in(client, email, password)
        assert answer.status_code == 200, answer.text
        client.headers["Authorization"] = f"Bearer {answer.json()['accessToken']}"
        yield client


def _code(answer: httpx.Response) -> tuple[int, str]:
    return answer.status_code, answer.json()["error"]["code"]


def _actions(admin: httpx.Client, user_id: str) -> list[str]:
    trail = admin.get(f"/api/v1/audit-logs?entityId={user_id}&limit=50").json()["items"]
    return [item["action"] for item in trail if item["entityId"] == user_id]


def test_the_password_one_is_given_opens_nothing(
    admin_client: httpx.Client, browser: httpx.Client
) -> None:
    """Whoever passed it on has read it."""
    invited = _invite(admin_client)
    email, given = str(invited["email"]), str(invited["temporaryPassword"])

    answer = _login(browser, email, given)
    assert _code(answer) == (403, "PASSWORD_CHANGE_REQUIRED")
    assert "plimsoll_refresh" not in browser.cookies

    # Not said to somebody who does not know it.
    assert _code(_login(browser, email, "not it")) == (401, "UNAUTHENTICATED")
    assert _code(_login(browser, email, "not it", MINE)) == (401, "UNAUTHENTICATED")

    assert _login(browser, email, given, MINE).status_code == 200
    assert _login(browser, email, given).status_code == 401
    assert _login(browser, email, given, MINE).status_code == 401
    assert _login(browser, email, MINE).status_code == 200
    # This is for the first time. Later it is done by whoever is signed in.
    assert _code(_login(browser, email, MINE, "another one of mine")) == (422, "VALIDATION_FAILED")
    assert "auth.password_changed" in _actions(admin_client, str(invited["id"]))


@pytest.mark.parametrize(
    ("new", "why"),
    [("eleven char", "at least 12"), (None, "password you have now"), ("EMAIL", "email address")],
)
def test_what_is_no_password(
    admin_client: httpx.Client, browser: httpx.Client, new: str | None, why: str
) -> None:
    invited = _invite(admin_client)
    email, given = str(invited["email"]), str(invited["temporaryPassword"])
    chosen = {None: given, "EMAIL": email.upper()}.get(new, new)
    answer = _login(browser, email, given, chosen)
    assert _code(answer) == (422, "VALIDATION_FAILED")
    assert why in answer.json()["error"]["message"]
    # And the one they were given is still good for choosing.
    assert _login(browser, email, given, MINE).status_code == 200


def test_changing_it_ends_every_other_session(admin_client: httpx.Client) -> None:
    invited = _invite(admin_client)
    email, given = str(invited["email"]), str(invited["temporaryPassword"])
    with _in(email, given) as here, _in(email, given) as elsewhere:
        assert here.get("/api/v1/auth/me").json()["signsInWith"] == "PASSWORD"
        body = {"currentPassword": f"{given}-own", "newPassword": MINE}
        wrong = here.post("/api/v1/auth/password", json={**body, "currentPassword": "not it"})
        assert _code(wrong) == (422, "VALIDATION_FAILED")
        short = here.post("/api/v1/auth/password", json={**body, "newPassword": "short"})
        assert _code(short) == (422, "VALIDATION_FAILED")
        assert elsewhere.post("/api/v1/auth/refresh").status_code == 200

        changed = here.post("/api/v1/auth/password", json=body)
        assert changed.status_code == 200, changed.text
        assert elsewhere.post("/api/v1/auth/refresh").status_code == 401
        assert here.post("/api/v1/auth/refresh").status_code == 200
        token = {"Authorization": f"Bearer {changed.json()['accessToken']}"}
        assert here.get("/api/v1/auth/me", headers=token).status_code == 200
        assert _login(elsewhere, email, f"{given}-own").status_code == 401
        assert _login(elsewhere, email, MINE).status_code == 200


def test_only_somebody_signed_in_has_one_to_change(
    admin_client: httpx.Client, browser: httpx.Client
) -> None:
    body = {"currentPassword": ADMIN["password"], "newPassword": MINE}
    assert browser.post("/api/v1/auth/password", json=body).status_code == 401
    key = {"name": f"no-{uuid.uuid4().hex[:8]}", "scopes": ["admin.system"]}
    made = admin_client.post("/api/v1/api-keys", json=key).json()
    with_it = {"Authorization": f"Bearer {made['secret']}"}
    answer = browser.post("/api/v1/auth/password", json=body, headers=with_it)
    assert _code(answer) == (403, "PERMISSION_DENIED")
    admin_client.delete(f"/api/v1/api-keys/{made['id']}")


def test_guessing_the_current_one_is_slowed_down(admin_client: httpx.Client) -> None:
    invited = _invite(admin_client)
    with _in(str(invited["email"]), str(invited["temporaryPassword"])) as open_page:
        body = {"currentPassword": "a guess", "newPassword": MINE}
        said = [open_page.post("/api/v1/auth/password", json=body).status_code for _ in range(12)]
    assert said[0] == 422 and said[-1] == 429


def test_an_administrator_replaces_one_that_is_forgotten(
    admin_client: httpx.Client, browser: httpx.Client
) -> None:
    invited = _invite(admin_client)
    email, first = str(invited["email"]), str(invited["temporaryPassword"])
    path = f"/api/v1/users/{invited['id']}/new-password"
    with _in(email, first) as signed_in:
        assert signed_in.post(path).status_code == 403
        answer = admin_client.post(path)
        assert answer.status_code == 200, answer.text
        second = answer.json()["temporaryPassword"]
        # Whoever has the old one is out, and so is what they were signed in to.
        assert signed_in.post("/api/v1/auth/refresh").status_code == 401
    assert _login(browser, email, f"{first}-own").status_code == 401
    assert _code(_login(browser, email, second)) == (403, "PASSWORD_CHANGE_REQUIRED")
    assert _login(browser, email, second, MINE).status_code == 200
    assert "user.password_replaced" in _actions(admin_client, str(invited["id"]))
    trail = admin_client.get("/api/v1/audit-logs?limit=50").text
    assert first not in trail and second not in trail


def test_for_whom_it_is_not_replaced(admin_client: httpx.Client) -> None:
    me = admin_client.get("/api/v1/auth/me").json()["id"]
    assert admin_client.post(f"/api/v1/users/{me}/new-password").status_code == 422
    assert admin_client.post(f"/api/v1/users/{uuid.uuid4()}/new-password").status_code == 404
    gone = _invite(admin_client)
    admin_client.post(f"/api/v1/users/{gone['id']}/deactivate").raise_for_status()
    assert admin_client.post(f"/api/v1/users/{gone['id']}/new-password").status_code == 409


ISSUER = "https://login.example"


async def _run(where: uuid.UUID, statement: str, /, **values: Any) -> None:
    async with session_for_org(where, EVERYTHING) as session:
        await session.execute(sa.text(statement), values)


@pytest.fixture
async def alone() -> Any:
    """An organisation with one administrator, who signs in through a provider."""
    org, admin = _make_org_with_one_admin()
    await _run(
        org,
        "INSERT INTO identity_providers (id, organization_id, issuer, client_id, "
        "  client_secret_ciphertext, client_secret_key_ref, allowed_domains, enabled) "
        "VALUES (gen_random_uuid(), :org, :issuer, 'plimsoll', 'x', 'x', '{example.com}', true)",
        org=org,
        issuer=ISSUER,
    )
    await _run(
        org,
        "INSERT INTO user_identities (organization_id, user_id, issuer, subject, client_id) "
        "VALUES (:org, :id, :issuer, 'them', 'plimsoll')",
        org=org,
        id=admin,
        issuer=ISSUER,
    )
    yield org, admin, await _email(org, admin)
    await _run(org, "DELETE FROM identity_providers")
    _drop_org(org)


async def _slug(org: uuid.UUID) -> str:
    async with session_for_org(org, EVERYTHING) as session:
        return str(await session.scalar(sa.text("SELECT slug FROM organizations")))


async def _email(org: uuid.UUID, user_id: uuid.UUID) -> str:
    async with session_for_org(org, EVERYTHING) as session:
        return str(
            await session.scalar(sa.text("SELECT email FROM users WHERE id = :id"), {"id": user_id})
        )


async def test_the_server_lets_an_organisation_in_that_locked_itself_out(
    alone: tuple[uuid.UUID, uuid.UUID, str], browser: httpx.Client
) -> None:
    """Its provider is gone, and nobody in it has a password or administers it."""
    org, admin, email = alone
    await _run(
        org,
        "UPDATE users SET password_hash = NULL, org_role = 'VIEWER', org_role_by_hand = false, "
        "  status = 'SUSPENDED' WHERE id = :id",
        id=admin,
    )
    with pytest.raises(SystemExit, match="deactivated"):
        await new_password(email, administrator=False)
    await _run(org, "UPDATE users SET status = 'ACTIVE' WHERE id = :id", id=admin)
    with pytest.raises(SystemExit, match="identity provider"):
        await new_password(email, administrator=False)
    await _run(org, "UPDATE users SET status = 'SUSPENDED' WHERE id = :id", id=admin)

    given = await new_password(email, administrator=True)
    assert _code(_login(browser, email, given)) == (403, "PASSWORD_CHANGE_REQUIRED")
    token = _login(browser, email, given, MINE).json()["accessToken"]
    me = _read(browser, "/api/v1/auth/me", Authorization=f"Bearer {token}")
    assert (me["orgRole"], me["signsInWith"]) == ("ORG_ADMIN", "PASSWORD")


async def test_the_server_replaces_a_forgotten_one(
    admin_client: httpx.Client, browser: httpx.Client
) -> None:
    invited = _invite(admin_client)
    given = await new_password(str(invited["email"]).upper(), administrator=False)
    assert _login(browser, str(invited["email"]), given, MINE).status_code == 200
    # They stay what they are.
    listed = _read(admin_client, "/api/v1/users")["items"]
    assert next(it for it in listed if it["id"] == invited["id"])["orgRole"] == "VIEWER"
    with pytest.raises(SystemExit, match="Nobody here"):
        await new_password("nobody@example.com", administrator=False)


@pytest.fixture
async def twice(
    admin_client: httpx.Client,
) -> AsyncIterator[tuple[str, uuid.UUID, dict[str, object]]]:
    """An address that one organisation invited, and another one's administrator has."""
    org, admin = _make_org_with_one_admin()
    email = await _email(org, admin)
    try:
        yield email, org, _invite(admin_client, email=email)
    finally:
        _drop_org(org)


def _whose(browser: httpx.Client, answer: httpx.Response) -> str:
    assert answer.status_code == 200, answer.text
    token = answer.json()["accessToken"]
    me = _read(browser, "/api/v1/auth/me", Authorization=f"Bearer {token}")
    return str(me["organizationId"])


async def test_an_address_that_others_invited_too_opens_ones_own_account(
    twice: tuple[str, uuid.UUID, dict[str, object]], browser: httpx.Client
) -> None:
    """The first who invited an address had it, and could keep somebody out of their own
    organisation."""
    email, org, invited = twice
    given = str(invited["temporaryPassword"])
    theirs = await new_password(email, administrator=False, organisation=await _slug(org))
    assert _whose(browser, _login(browser, email, theirs, MINE)) == str(org)
    # And the other account is there, for whoever has its password.
    assert _code(_login(browser, email, given)) == (403, "PASSWORD_CHANGE_REQUIRED")
    assert _whose(browser, _login(browser, email, given, "another one of mine")) != str(org)
    assert _whose(browser, _login(browser, email, MINE)) == str(org)


async def test_the_same_password_in_two_is_a_question(
    twice: tuple[str, uuid.UUID, dict[str, object]], browser: httpx.Client
) -> None:
    email, org, invited = twice
    slug = await _slug(org)
    with pytest.raises(SystemExit, match=f"more than one.*{slug}"):
        await new_password(email, administrator=False)
    with pytest.raises(SystemExit, match=r"Nobody here has the address .* in nowhere"):
        await new_password(email, administrator=False, organisation="nowhere")
    theirs = await new_password(email, administrator=False, organisation=slug)
    _login(browser, email, theirs, MINE).raise_for_status()
    _login(browser, email, str(invited["temporaryPassword"]), MINE).raise_for_status()

    asked = _login(browser, email, MINE)
    assert _code(asked) == (409, "CONFLICT")
    assert "plimsoll_refresh" not in httpx.Cookies(asked.cookies)
    among = [it["slug"] for it in asked.json()["error"]["details"]["organizations"]]
    assert sorted(among) == sorted([slug, "demo"])
    # Nobody is told who does not know it, and naming one opens nothing by itself.
    assert _code(_login(browser, email, "not it at all")) == (401, "UNAUTHENTICATED")

    def into(one: str, password: str = MINE) -> httpx.Response:
        body = {"email": email, "password": password, "organization": one}
        return browser.post("/api/v1/auth/login", json=body)

    assert _whose(browser, into(slug)) == str(org)
    assert _whose(browser, into("demo")) != str(org)
    assert _code(into("nowhere")) == (401, "UNAUTHENTICATED")
    assert _code(into(slug, "not it at all")) == (401, "UNAUTHENTICATED")

    # A password that is changed in one leaves the other as it is.
    await _run(org, "UPDATE users SET status = 'SUSPENDED'")
    assert _whose(browser, _login(browser, email, MINE)) != str(org)


async def test_an_account_elsewhere_does_not_open_one_to_more_guesses(
    twice: tuple[str, uuid.UUID, dict[str, object]], browser: httpx.Client
) -> None:
    """Whoever runs one organisation can invite the address of somebody in another, and is
    told that password. It used to clear the count of the guesses at the other account."""
    email, org, invited = twice
    theirs = await new_password(email, administrator=False, organisation=await _slug(org))
    _login(browser, email, theirs, MINE).raise_for_status()

    answers = []
    for guess in range(14):
        # Opens nothing, because it is temporary, and is right all the same.
        assert _login(browser, email, str(invited["temporaryPassword"])).status_code == 403
        answers.append(_login(browser, email, f"guess number {guess}").status_code)
    assert answers == [401] * 8 + [429] * 6
    # Not even the right one is looked at, and nobody is told that it was wrong.
    assert _login(browser, email, MINE).status_code == 429


async def test_a_wrong_password_is_in_the_trail_of_each_and_not_from_where(
    admin_client: httpx.Client,
    twice: tuple[str, uuid.UUID, dict[str, object]],
    browser: httpx.Client,
) -> None:
    """The other's own person may have mistyped, and any organisation can invite any address."""
    email, org, invited = twice

    async def theirs() -> list[str | None]:
        async with session_for_org(org, EVERYTHING) as session:
            said = "SELECT ip_address FROM audit_logs WHERE action = 'auth.sign_in_refused'"
            return [None if ip is None else str(ip) for ip in await session.scalars(sa.text(said))]

    def ours() -> list[str | None]:
        found = _read(admin_client, "/api/v1/audit-logs?action=auth.sign_in_refused&limit=50")
        return [it["ipAddress"] for it in found["items"] if it["entityId"] == str(invited["id"])]

    async def until(there: int, here: int) -> None:
        # Written after the answer, so that it takes no longer for an address that exists.
        for _ in range(50):
            if (len(await theirs()), len(ours())) == (there, here):
                return
            await asyncio.sleep(0.1)
        raise AssertionError((await theirs(), ours()))

    _login(browser, email, "not it at all")
    await until(1, 1)
    assert await theirs() == ours() == [None]

    # Whoever says where to does not try the other, which hears nothing of it.
    assert _login(browser, email, "not it either", into=await _slug(org)).status_code == 401
    await until(2, 1)
    assert len([ip for ip in await theirs() if ip]) == 1


def test_whoever_was_here_before_keeps_the_password_they_have(browser: httpx.Client) -> None:
    assert _login(browser, ADMIN["email"], ADMIN["password"]).status_code == 200
