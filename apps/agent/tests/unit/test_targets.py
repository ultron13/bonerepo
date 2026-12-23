"""Invariant 8's second gate, inside the generator.

The first check happened minutes earlier against configuration that could have
changed. This one happens where the traffic actually leaves the machine. The
rules themselves are tested with the contracts, where both gates get them.
"""

import socket
from typing import Any

import pytest

from plimsoll_agent.targets import TargetRefused, refuse_blocked_addresses, refuse_disallowed
from plimsoll_contracts.jmx import PlanSummary, PlanTarget


def _plan(*hosts: str) -> PlanSummary:
    return PlanSummary(targets=[PlanTarget("http", host, None) for host in hosts])


def test_a_permitted_host_passes_and_is_named() -> None:
    passed = refuse_disallowed(_plan("demo-target"), allowlist=["demo-target"], variables={})
    assert passed == ["demo-target"]


def test_a_host_outside_the_allowlist_is_refused() -> None:
    with pytest.raises(TargetRefused, match=r"evil\.example\.com"):
        refuse_disallowed(
            _plan("demo-target", "evil.example.com"), allowlist=["demo-target"], variables={}
        )


def test_a_variable_host_is_resolved_before_checking() -> None:
    plan = _plan("${API_HOST}")
    refuse_disallowed(plan, allowlist=["demo-target"], variables={"API_HOST": "demo-target"})
    with pytest.raises(TargetRefused):
        refuse_disallowed(plan, allowlist=["demo-target"], variables={"API_HOST": "elsewhere.test"})


def test_an_unresolvable_variable_is_refused() -> None:
    """Unknown is not the same as permitted."""
    with pytest.raises(TargetRefused, match="unresolved"):
        refuse_disallowed(_plan("${MISSING}"), allowlist=["demo-target"], variables={})


@pytest.mark.parametrize("plan", [_plan(), _plan("demo-target")])
def test_an_empty_allowlist_permits_nothing(plan: PlanSummary) -> None:
    """There is no permit-all state (ADR-0007)."""
    with pytest.raises(TargetRefused):
        refuse_disallowed(plan, allowlist=[], variables={})


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"])
def test_a_permitted_name_that_now_points_inward_is_refused(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name passed. What it resolves to is what gets the traffic."""

    def resolve(*_: Any, **__: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    with pytest.raises(TargetRefused, match="never a target"):
        refuse_blocked_addresses(["demo-target"])
