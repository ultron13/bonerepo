"""Choosing a password, changing it, and what happens when it is forgotten."""

import uuid
from collections.abc import Iterator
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


def _login(client: httpx.Client, email: str, password: str, new: str | None = None) -> Any:
    body = {"email": email, "password": password, "newPassword": new}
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


def test_whoever_was_here_before_keeps_the_password_they_have(browser: httpx.Client) -> None:
    assert _login(browser, ADMIN["email"], ADMIN["password"]).status_code == 200
