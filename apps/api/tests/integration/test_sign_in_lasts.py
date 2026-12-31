"""How long a sign-in through the provider counts, and what ends it. ADR-0015."""

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import jwt
import pytest

from tests.integration.conftest import API_URL, own, sign_in
from tests.integration.test_group_roles import Somebody, _give, _new
from tests.integration.test_project_members import People, people  # noqa: F401
from tests.integration.test_project_reach import _as_owner
from tests.integration.test_sso import _sign_in, _slug, configured  # noqa: F401

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/organization-settings"


class Browser:
    """Holds the cookie of a session, as a browser does."""

    def __init__(self, cookie: str) -> None:
        self.client = httpx.Client(base_url=API_URL, timeout=30)
        self.client.cookies.set("plimsoll_refresh", cookie, path="/api/v1/auth")

    def comes_back(self) -> httpx.Response:
        return self.client.post("/api/v1/auth/refresh")


def _through_the_provider(start_url: str) -> tuple[str, Browser]:
    somebody = Somebody(start_url)
    answer = _sign_in(start_url, plimsoll_email=somebody.email)
    return somebody.email, Browser(answer.cookies["plimsoll_refresh"])


def _began(org: str, email: str, hours: float) -> None:
    _as_owner(
        org,
        "UPDATE refresh_token_families SET created_at = now() - make_interval(secs => :ago) "
        "WHERE user_id = (SELECT id FROM users WHERE email = :email)",
        ago=hours * 3600,
        email=email,
    )


@pytest.fixture
def kept(people: People, configured: dict[str, str]) -> Iterator[dict[str, Any]]:  # noqa: F811
    """What was set is put back, and what was never set is so again."""
    yield people.admin.get(SETTINGS).json()
    _as_owner(
        configured["org"],
        "UPDATE organizations SET settings = settings - 'signInHours' WHERE id = :org",
        org=configured["org"],
    )


def test_the_provider_is_asked_again_after_twelve_hours(
    people: People,  # noqa: F811
    kept: dict[str, Any],
    configured: dict[str, str],  # noqa: F811
) -> None:
    # The administrators' group has a role.
    assert kept["signInHours"] == 12
    email, browser = _through_the_provider(configured["startUrl"])
    _began(configured["org"], email, 11.9)
    assert browser.comes_back().status_code == 200
    _began(configured["org"], email, 12.1)
    for _ in range(2):
        # It is told where to go, as often as it asks. Asking does not look like a theft.
        ended = browser.comes_back()
        assert ended.status_code == 401
        assert ended.json()["error"]["details"] == {"signInAgain": _slug(people.admin)}
    # A longer time counts for a session that is there, and so does a shorter one.
    for hours, status in ((24, 200), (4, 401)):
        put = people.admin.put(SETTINGS, json={**kept, "signInHours": hours})
        assert put.status_code == 200 and put.json()["signInHours"] == hours
        assert browser.comes_back().status_code == status


def test_a_token_does_not_outlive_the_session(
    kept: dict[str, Any],
    configured: dict[str, str],  # noqa: F811
) -> None:
    """Twelve hours at most, and not twelve and a quarter."""
    email, browser = _through_the_provider(configured["startUrl"])
    _began(configured["org"], email, 12 - 1 / 60)
    said = browser.comes_back().json()
    claims = jwt.decode(said["accessToken"], options={"verify_signature": False})
    assert 0 < claims["exp"] - claims["iat"] <= 60
    assert 0 < said["expiresIn"] <= 60


def _with_a_password(team: People, email: str, role: str) -> tuple[str, Browser]:
    body = {"email": email, "name": "Both", "orgRole": role}
    invited = team.admin.post("/api/v1/users", json=body).json()
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        sign_in(client, email, invited["temporaryPassword"]).raise_for_status()
        return own(invited["temporaryPassword"]), Browser(client.cookies["plimsoll_refresh"])


def _password(email: str, password: str) -> httpx.Response:
    account = {"email": email, "password": password}
    return httpx.post(f"{API_URL}/api/v1/auth/login", json=account, timeout=30)


def test_a_password_does_not_go_round_the_provider(
    people: People,  # noqa: F811
    kept: dict[str, Any],
    configured: dict[str, str],  # noqa: F811
) -> None:
    """Whoever is known there comes in when the provider says so, and with the groups it says.
    Their password said neither, and kept what a group gave them for thirty days."""
    email = Somebody(configured["startUrl"]).email
    password, by_password = _with_a_password(people, email, "TESTER")
    # Until they are known there, it is what they have.
    _began(configured["org"], email, 13)
    assert by_password.comes_back().status_code == 200
    assert _password(email, password).status_code == 200

    _sign_in(configured["startUrl"], plimsoll_email=email)
    refused = _password(email, password)
    assert refused.status_code == 403
    assert refused.json()["error"]["details"] == {"signInWith": _slug(people.admin)}
    # Not told to whoever does not know it.
    assert _password(email, "not it").status_code == 401
    # And a session that it began ends with the others.
    _began(configured["org"], email, 13)
    assert "signInAgain" in by_password.comes_back().text

    listed = people.admin.get("/api/v1/users").json()["items"]
    them = next(item for item in listed if item["email"] == email)
    assert them["signsInWith"] == "PROVIDER"
    assert people.admin.post(f"/api/v1/users/{them['id']}/new-password").status_code == 409

    people.admin.delete("/api/v1/identity-provider").raise_for_status()
    assert _password(email, password).status_code == 200


def test_an_administrator_by_hand_keeps_the_password(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    """A provider that broke is mended by somebody who can come in without it. Where a group
    makes administrators, coming through the provider ends what was given by hand."""
    for group in people.admin.get("/api/v1/organization-groups").json()["items"]:
        people.admin.delete(f"/api/v1/organization-groups/{group['id']}")
    _give(people.admin, "/api/v1/organization-groups", _new("team"), "VIEWER")
    email = Somebody(configured["startUrl"]).email
    password, by_password = _with_a_password(people, email, "ORG_ADMIN")
    through = Browser(
        _sign_in(configured["startUrl"], plimsoll_email=email).cookies["plimsoll_refresh"]
    )
    assert _password(email, password).status_code == 200
    _began(configured["org"], email, 13)
    assert by_password.comes_back().status_code == 200
    assert "signInAgain" in through.comes_back().text
    for group in people.admin.get("/api/v1/organization-groups").json()["items"]:
        people.admin.delete(f"/api/v1/organization-groups/{group['id']}")


def test_without_a_group_that_has_a_role_nothing_changes(
    people: People,  # noqa: F811
    kept: dict[str, Any],
    configured: dict[str, str],  # noqa: F811
) -> None:
    for group in people.admin.get("/api/v1/organization-groups").json()["items"]:
        people.admin.delete(f"/api/v1/organization-groups/{group['id']}")
    assert people.admin.get(SETTINGS).json()["signInHours"] == 336
    # A page that sends back what it read does not fix it at that.
    people.admin.put(SETTINGS, json=people.admin.get(SETTINGS).json())
    email, browser = _through_the_provider(configured["startUrl"])
    _began(configured["org"], email, 24 * 13)
    assert browser.comes_back().status_code == 200
    _give(people.admin, "/api/v1/organization-groups", _new("team"), "VIEWER")
    assert people.admin.get(SETTINGS).json()["signInHours"] == 12
    assert browser.comes_back().status_code == 401
    for group in people.admin.get("/api/v1/organization-groups").json()["items"]:
        people.admin.delete(f"/api/v1/organization-groups/{group['id']}")


def test_nobody_is_sent_to_a_provider_that_is_gone(
    people: People,  # noqa: F811
    kept: dict[str, Any],
    configured: dict[str, str],  # noqa: F811
) -> None:
    email, browser = _through_the_provider(configured["startUrl"])
    _began(configured["org"], email, 13)
    people.admin.delete("/api/v1/identity-provider")
    ended = browser.comes_back()
    assert ended.status_code == 401 and "signInAgain" not in ended.text


def test_what_can_be_chosen(people: People, kept: dict[str, Any]) -> None:  # noqa: F811
    for wrong in (0, 337, 1.5):
        answer = people.admin.put(SETTINGS, json={**kept, "signInHours": wrong})
        assert answer.status_code == 422, wrong
    assert people.admin.put(SETTINGS, json={"newProjects": "ORGANIZATION"}).status_code == 200
    assert people.admin.get(SETTINGS).json() == kept
    people.admin.put(SETTINGS, json={**kept, "signInHours": 8})
    said = people.admin.get(
        "/api/v1/audit-logs", params={"action": "organization.settings_updated"}
    ).json()["items"][0]
    assert said["metadata"] == {"signInHours": {"before": 12, "after": 8}}


def test_a_token_that_is_not_known_learns_nothing(configured: dict[str, str]) -> None:  # noqa: F811
    assert "signInAgain" not in Browser(uuid.uuid4().hex).comes_back().text
