"""Invariant 8's second gate, evaluated where the traffic leaves.

The rules are the control plane's own, from the package both ends share. What
is added here is the address: a name that was permitted minutes ago may by now
point at this host's loopback or its metadata service.
"""

from __future__ import annotations

import ipaddress
import socket

from plimsoll_contracts.jmx import PlanSummary
from plimsoll_contracts.targets import is_blocked, judge, refused_elements


class TargetRefused(Exception):
    """A target this generator is not permitted to reach."""


def refuse_disallowed(
    summary: PlanSummary,
    *,
    allowlist: list[str],
    variables: dict[str, str],
    allowed_elements: list[str] | None = None,
) -> list[str]:
    """Raises rather than reporting: this is the last gate before traffic.
    Returns the hosts that passed."""
    verdict = judge(summary, variables, allowlist)
    if not verdict.ok:
        # Unknown is not the same as permitted, and neither is nothing.
        refused = verdict.rejected + [f"{host} (unresolved)" for host in verdict.unresolved]
        raise TargetRefused(
            "These targets are not permitted by the organisation's policy: "
            + (", ".join(refused) or "the plan names no target")
        )
    if refused := refused_elements(summary, allowed_elements or []):
        raise TargetRefused("These elements are not permitted: " + "; ".join(refused) + ".")
    return verdict.allowed


def refuse_blocked_addresses(hosts: list[str]) -> None:
    for host in hosts:
        try:
            found = {str(entry[4][0]) for entry in socket.getaddrinfo(host, None)}
        except OSError as exc:
            raise TargetRefused(f"{host} does not resolve from this generator.") from exc
        for address in found:
            bare = str(ipaddress.ip_address(address.split("%", 1)[0]))
            if is_blocked(bare):
                raise TargetRefused(f"{host} resolves to {bare}, which is never a target.")
