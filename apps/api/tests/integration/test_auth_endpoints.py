import os

import httpx
import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PLIMSOLL_TEST_API_URL", "http://localhost:8000")
COOKIE = "plimsoll_refresh"
ADMIN = {"email": "admin@demo.plimsoll.dev", "password": "plimsoll-demo-password"}


def test_login_returns_an_access_token() -> None:
    response = httpx.post(f"{API}/api/v1/auth/login", json=ADMIN, timeout=10)
    assert response.status_code == 200
    assert response.json()["accessToken"]


def test_login_with_a_wrong_password_is_unauthenticated() -> None:
    response = httpx.post(
        f"{API}/api/v1/auth/login",
        json={**ADMIN, "password": "wrong"},
        timeout=10,
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_login_with_an_unknown_email_is_unauthenticated() -> None:
    response = httpx.post(
        f"{API}/api/v1/auth/login",
        json={"email": "nobody@demo.plimsoll.dev", "password": "whatever"},
        timeout=10,
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_me_requires_a_token() -> None:
    assert httpx.get(f"{API}/api/v1/auth/me", timeout=10).status_code == 401


def test_me_returns_the_principal() -> None:
    token = httpx.post(f"{API}/api/v1/auth/login", json=ADMIN, timeout=10).json()["accessToken"]
    response = httpx.get(
        f"{API}/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == ADMIN["email"]
    assert body["orgRole"] == "ORG_ADMIN"


def _refresh(token: str) -> httpx.Response:
    return httpx.post(f"{API}/api/v1/auth/refresh", cookies={COOKIE: token}, timeout=10)


def _sign_in() -> str:
    response = httpx.post(f"{API}/api/v1/auth/login", json=ADMIN, timeout=10)
    return response.cookies[COOKIE]


def test_a_replayed_token_ends_the_session_it_was_stolen_from() -> None:
    """Asked over HTTP, where it matters. The service revoked the family and the
    request that asked it to then rolled the revocation back, so whoever stole
    a token kept the session and only its owner was refused."""
    first = _sign_in()
    second = _refresh(first).cookies[COOKIE]
    newest = _refresh(second).cookies[COOKIE]

    assert _refresh(first).status_code == 401
    assert _refresh(newest).status_code == 401


def test_two_tabs_waking_together_both_stay_signed_in() -> None:
    first = _sign_in()
    winner = _refresh(first)
    behind = _refresh(first)
    assert winner.status_code == behind.status_code == 200
    # The one a moment behind is told who it is, and given no second token: the
    # browser already holds the newest.
    assert behind.json()["accessToken"]
    assert COOKIE not in behind.cookies
    assert _refresh(winner.cookies[COOKIE]).status_code == 200


def test_signing_out_ends_the_session_and_not_only_the_cookie() -> None:
    token = _sign_in()
    signed_out = httpx.post(f"{API}/api/v1/auth/logout", cookies={COOKIE: token}, timeout=10)
    assert signed_out.status_code == 204
    assert _refresh(token).status_code == 401


def test_logout_clears_the_refresh_cookie() -> None:
    with httpx.Client(base_url=API, timeout=10) as client:
        client.post("/api/v1/auth/login", json=ADMIN)
        assert client.cookies.get("plimsoll_refresh")
        assert client.post("/api/v1/auth/logout").status_code == 204
        assert not client.cookies.get("plimsoll_refresh")
