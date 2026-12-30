"""How long a sign-in through the provider counts, and what ends it. ADR-0015."""

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import jwt
import pytest

from tests.integration.conftest import API_URL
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


def test_a_sign_in_with_a_password_is_not_asked_again(
    people: People,  # noqa: F811
    kept: dict[str, Any],
    configured: dict[str, str],  # noqa: F811
) -> None:
    """And the same person's through the provider is."""
    email = Somebody(configured["startUrl"]).email
    invited = people.admin.post(
        "/api/v1/users", json={"email": email, "name": "Both", "orgRole": "TESTER"}
    ).json()
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        client.post(
            "/api/v1/auth/login", json={"email": email, "password": invited["temporaryPassword"]}
        )
        by_password = Browser(client.cookies["plimsoll_refresh"])
    through = Browser(
        _sign_in(configured["startUrl"], plimsoll_email=email).cookies["plimsoll_refresh"]
    )
    _began(configured["org"], email, 13)
    assert by_password.comes_back().status_code == 200
    assert "signInAgain" in through.comes_back().text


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
