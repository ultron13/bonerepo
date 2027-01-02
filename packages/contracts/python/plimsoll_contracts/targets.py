"""Whether a plan may send traffic where it says it will.

Decided twice -- by the control plane when a run is requested, and by the agent
where the traffic leaves -- from this one implementation. Two copies of a
security rule are one copy and one bug.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from plimsoll_contracts.jmx import EXTRACTED_SUFFIX, PROPERTY, VARIABLE, PlanSummary

# A variable may be defined in terms of another; this stops a cycle.
MAX_EXPANSIONS = 5

HOSTNAME = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*$")

# Blocked from generator containers regardless of allowlist, so an entry that
# would permit one is refused at write time rather than surprising a run.
BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::/127"),
    # IPv4 written as IPv6, which would otherwise step around the lines above.
    ipaddress.ip_network("::ffff:0:0/96"),
    ipaddress.ip_network("fe80::/10"),
    # The AWS metadata service over IPv6.
    ipaddress.ip_network("fd00:ec2::/32"),
]
# Where a cloud's own machines ask who they are, and some of them for their credentials. Each
# is one address in a range that is somebody's ordinary network, so a policy may have the
# range, and never this address.
CLOUD_ADDRESSES = [
    ipaddress.ip_network("100.100.100.200/32"),  # Alibaba Cloud
    ipaddress.ip_network("168.63.129.16/32"),  # Azure's host
    ipaddress.ip_network("192.0.0.192/32"),  # Oracle Cloud, the classic one
    ipaddress.ip_network("fd20:ce::254/128"),  # Google Cloud
    ipaddress.ip_network("fd00:c1::a9fe:a9fe/128"),  # Oracle Cloud
]


def _behind_nat64(network: ipaddress.IPv4Network) -> ipaddress.IPv6Network:
    """The same places as a network without IPv4 reaches them (RFC 6052)."""
    first = int(ipaddress.IPv6Address("64:ff9b::")) + int(network.network_address)
    return ipaddress.IPv6Network((first, 96 + network.prefixlen))


NEVER = [*BLOCKED_NETWORKS, *CLOUD_ADDRESSES]
NEVER += [_behind_nat64(network) for network in NEVER if network.version == 4]
BLOCKED_NAMES = {"localhost", "metadata.google.internal", "metadata"}


def is_cidr(value: str) -> bool:
    if "/" not in value:
        return False
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        return False
    return True


def is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def is_plain_hostname(host: str) -> bool:
    last = host.rsplit(".", 1)[-1]
    numeric = last.isdigit() or last.startswith("0x")
    return bool(HOSTNAME.match(host)) and not numeric


def is_blocked(host: str) -> bool:
    """Loopback, link-local, and metadata hosts, whatever the allowlist says: a
    suffix rule such as ".internal" must not reach one by covering it."""
    if host in BLOCKED_NAMES or host.endswith(".localhost"):
        return True
    return is_address(host) and any(ipaddress.ip_address(host) in network for network in NEVER)


def never_in(network: str) -> list[str]:
    """What stays closed of a network that a policy permits. All of it, if it is inside."""
    permitted = ipaddress.ip_network(network, strict=False)
    return [
        str(blocked)
        for blocked in NEVER
        if blocked.version == permitted.version and blocked.overlaps(permitted)
    ]


def matches_allowlist(host: str, entries: list[str]) -> bool:
    """Matched on the host as written in the plan.

    No DNS resolution here: resolving at admission would open exactly the
    repoint window the agent's second check exists to close.
    """
    candidate = host.strip().lower().removeprefix("[").removesuffix("]").removesuffix(".")
    if not candidate or is_blocked(candidate):
        return False
    # Anything but a plain name or address -- "evil.com/x.example.com", or
    # "127.1", which resolvers accept as loopback -- means something different
    # to whatever connects than it does here.
    if not is_address(candidate) and not is_plain_hostname(candidate):
        return False

    for entry in entries:
        rule = entry.strip().lower()
        if is_cidr(rule):
            if is_address(candidate) and ipaddress.ip_address(candidate) in ipaddress.ip_network(
                rule, strict=False
            ):
                return True
        elif rule.startswith("."):
            suffix = rule.removeprefix(".")
            if candidate == suffix or candidate.endswith(f".{suffix}"):
                return True
        elif candidate == rule:
            return True
    return False


def within(permitted: list[str], wanted: list[str]) -> list[str]:
    """The entries that permit what both lists permit, and nothing else.

    Two entries overlap only when one is inside the other, so the narrower of each
    pair says it exactly.
    """

    def covers(outer: str, inner: str) -> bool:
        if outer == inner:
            return True
        if is_cidr(inner):
            if not is_cidr(outer):
                return False
            wide = ipaddress.ip_network(outer, strict=False)
            narrow = ipaddress.ip_network(inner, strict=False)
            return wide.version == narrow.version and narrow.subnet_of(wide)  # type: ignore[arg-type]
        if inner.startswith("."):
            return outer.startswith(".") and inner.endswith(outer)
        return matches_allowlist(inner, [outer])

    both = set()
    for one in (entry.strip().lower() for entry in permitted):
        for other in (entry.strip().lower() for entry in wanted):
            if covers(one, other):
                both.add(other)
            elif covers(other, one):
                both.add(one)
    return sorted(both)


def resolve_host(host: str, summary: PlanSummary, stored: Mapping[str, str]) -> str | None:
    """The host JMeter will connect to, or None when only the run will know.

    None is a refusal: a host nobody can name cannot be checked.
    """

    def variable(match: re.Match[str]) -> str:
        name = match.group(1)
        # An extractor called TOKEN sets TOKEN_1 as well.
        if name in summary.runtime or EXTRACTED_SUFFIX.sub("", name) in summary.runtime:
            return match.group(0)
        return summary.defined.get(name, stored.get(name, match.group(0)))

    def prop(match: re.Match[str]) -> str:
        late = summary.runtime_properties
        if late is None or match.group(1) in late:
            # Set by the plan itself, before this or after it.
            return match.group(0)
        return stored.get(match.group(1)) or (match.group(2) or "").strip() or match.group(0)

    resolved = host.strip()
    for _ in range(MAX_EXPANSIONS):
        if "${" not in resolved:
            return resolved
        resolved = PROPERTY.sub(prop, VARIABLE.sub(variable, resolved))
    return None if "${" in resolved else resolved


@dataclass(frozen=True)
class Judgement:
    allowed: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Naming nothing is not permission: there is no permit-all state."""
        return bool(self.allowed) and not self.rejected and not self.unresolved


def judge(summary: PlanSummary, stored: Mapping[str, str], allowlist: list[str]) -> Judgement:
    allowed: set[str] = set()
    rejected: set[str] = set()
    unresolved: set[str] = set()
    for target in summary.targets:
        resolved = resolve_host(target.host, summary, stored)
        if resolved is None:
            unresolved.add(target.host)
        elif matches_allowlist(resolved, allowlist):
            allowed.add(resolved)
        else:
            rejected.add(
                resolved if resolved == target.host else f"{resolved} (from {target.host})"
            )
    return Judgement(sorted(allowed), sorted(rejected), sorted(unresolved))


def refused_elements(summary: PlanSummary, permitted: list[str]) -> list[str]:
    """Each in words. Asked where `judge` is, for the same reason."""
    return [
        f"{item.testclass} {item.name!r} {item.reason}"
        for item in summary.refused
        if item.testclass not in permitted
    ]


def reachable(allowed: list[str], allowlist: list[str]) -> tuple[list[str], list[str]]:
    """What a run's network lets through, as names or addresses and as networks.

    The hosts its plan names, and whatever else its organisation permits by an exact
    name or a network, because a redirect to a sign-in page is not in any plan. A
    suffix such as ".example.com" cannot be listed, so a host that only a suffix
    covers has to be in the plan.
    """
    entries = [entry.strip().lower() for entry in allowlist]
    names = {entry for entry in entries if not entry.startswith(".") and not is_cidr(entry)}
    hosts = {host.strip("[]").rstrip(".").lower() for host in allowed} | names
    return sorted(host for host in hosts if not is_blocked(host)), sorted(filter(is_cidr, entries))
