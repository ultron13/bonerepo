"""Where a commit is told, what it is told, and what is never said."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from plimsoll_api.config import get_settings
from plimsoll_api.git import github

SHA = "a" * 40


@pytest.fixture(autouse=True)
def _own_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "git_allowed_hosts", "git.lan")


@pytest.mark.parametrize(
    ("address", "place"),
    [
        ("https://github.com/acme/plans.git", "https://api.github.com/repos/acme/plans"),
        ("https://GitHub.com/acme/plans/", "https://api.github.com/repos/acme/plans"),
        ("git@github.com:acme/my.plans.git", "https://api.github.com/repos/acme/my.plans"),
        ("ssh://git@github.com:22/acme/plans", "https://api.github.com/repos/acme/plans"),
        ("https://git.acme.dev/a/b", "https://git.acme.dev/api/v3/repos/a/b"),
        ("https://git.acme.dev:8443/a/b", "https://git.acme.dev:8443/api/v3/repos/a/b"),
        ("ssh://git@git.acme.dev:2222/a/b", "https://git.acme.dev/api/v3/repos/a/b"),
        ("http://git.lan/a/b.git", "http://git.lan/api/v3/repos/a/b"),
    ],
)
def test_every_way_of_writing_an_address_finds_the_api(address: str, place: str) -> None:
    assert github.api_of(address) == place


@pytest.mark.parametrize(
    ("address", "why"),
    [
        ("https://gitlab.com/a/b", "gitlab.com is not GitHub"),
        ("http://git.acme.dev/a/b", "plain http"),
        ("https://github.com/a", "owner/name"),
        ("https://github.com/a/../b", "owner/name"),
        ("https://github.com/a/..", "owner/name"),
        ("https://github.com/a/b%2f..%2fc", "owner/name"),
        ("https://github.com/a/b/c", "owner/name"),
    ],
)
def test_an_address_that_is_not_one_is_refused(address: str, why: str) -> None:
    with pytest.raises(github.NotTold, match=why):
        github.api_of(address)


def _run(**given: Any) -> Any:
    kept = {"run_number": 12, "status": "COMPLETED", "sla_result": "PASS", "degraded": False}
    return SimpleNamespace(**{**kept, "summary": {}, "ended_at": datetime.now(UTC), **given})


BROKEN = {"sla": {"rules": [{"name": "Secret plan", "verdict": "FAIL", "detail": "900 ms"}]}}


@pytest.mark.parametrize(
    ("given", "state", "words"),
    [
        ({"ended_at": None, "status": "RUNNING"}, "pending", "goes on"),
        ({}, "success", "Run 12 passed."),
        ({"sla_result": "WARNING"}, "success", "with a warning"),
        ({"sla_result": "FAIL", "summary": BROKEN}, "failure", "broke a limit"),
        # A build must not go green on these, nor blame the change.
        ({"sla_result": "INCONCLUSIVE"}, "error", "proved nothing"),
        ({"degraded": True}, "error", "proved nothing"),
        ({"status": "FAILED", "sla_result": None}, "error", "could not run"),
        ({"status": "CANCELLED", "sla_result": None}, "error", "was cancelled"),
    ],
)
def test_each_end_of_a_run_has_its_state(given: dict[str, Any], state: str, words: str) -> None:
    said = github.said_of(_run(**given))
    assert said.state == state and words in said.description
    # Whoever reads the repository reads this.
    assert "Secret" not in said.description and "900" not in said.description


async def _tell(monkeypatch: pytest.MonkeyPatch, answer: Any, secret: bytes = b"gh-tok") -> Any:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, headers={"location": "https://evil.test/"}, text="gh-tok")

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kept: real(transport=httpx.MockTransport(respond), **kept),
    )
    monkeypatch.setattr(github, "resolved_targets", lambda url, **_: ["140.82.112.5"])
    try:
        await github.tell(
            "https://github.com/acme/plans",
            secret,
            SHA,
            context="plimsoll/SHOP/Checkout",
            said=github.Said("success", "Run 12 passed."),
            link="https://p.test/runs/1",
        )
    finally:
        # Never asked for again somewhere else.
        assert len(seen) == 1
    return seen[0]


@pytest.mark.parametrize("secret", [b"gh-tok", b"octocat:gh-tok", b"gh-tok\n"])
async def test_it_goes_to_the_address_that_was_checked(
    secret: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = await _tell(monkeypatch, 201, secret)
    assert request.url.host == "140.82.112.5"
    assert request.headers["host"] == "api.github.com"
    assert request.extensions["sni_hostname"] == "api.github.com"
    assert request.headers["authorization"] == "Bearer gh-tok"
    assert request.url.path == f"/repos/acme/plans/statuses/{SHA}"


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (401, "does not know the token"),
        (403, "may not write"),
        (404, "no such repository"),
        (422, "does not know the commit"),
        # Followed, it would take the token along.
        (307, "answered 307"),
        (502, "answered 502"),
        (httpx.ConnectError("Bearer gh-tok"), "could not be reached"),
    ],
)
async def test_why_it_did_not_arrive_never_holds_the_token(
    answer: Any, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(github.NotTold, match=why) as caught:
        await _tell(monkeypatch, answer)
    assert "gh-tok" not in str(caught.value)
