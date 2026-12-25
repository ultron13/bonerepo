import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "images" / "demo-target"))

from app import FAIL_EVERY, LATENCY_PROFILE_MS, _serve, app


def test_every_documented_endpoint_exists() -> None:
    client = TestClient(app)
    for path in ("/login", "/browse", "/cart", "/checkout"):
        assert client.get(path).status_code in (200, 500)


def test_healthz_never_fails() -> None:
    client = TestClient(app)
    for _ in range(20):
        assert client.get("/healthz").status_code == 200


def test_latency_profile_covers_every_endpoint_and_is_ordered() -> None:
    assert set(LATENCY_PROFILE_MS) == {"login", "browse", "cart", "checkout"}
    for low, high in LATENCY_PROFILE_MS.values():
        assert 0 < low < high


def test_error_rate_is_low_but_non_zero() -> None:
    assert 0 < 1 / FAIL_EVERY < 0.05


async def test_exactly_one_request_in_a_hundred_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Counted, not drawn: a run of a few hundred requests always meets some,
    so a run that reports none has lost them."""

    async def at_once(_: float) -> None:
        return None

    monkeypatch.setattr("app.asyncio.sleep", at_once)
    failed = 0
    for _ in range(FAIL_EVERY * 3):
        try:
            await _serve("cart")
        except HTTPException:
            failed += 1
    assert failed == 3
