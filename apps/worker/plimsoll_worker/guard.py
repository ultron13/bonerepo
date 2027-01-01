"""Keeps one generator to the addresses its run may reach, on Docker.

Kubernetes has NetworkPolicy. Docker has nothing like it, so this runs in a small
container beside each generator that shares its network and nothing else. It may
change that network's rules and the generator may not: a plan can run any code it
likes in there and still not undo them.

It looks the names up itself, from where the generator stands, and goes on doing so.
It says one line when the rules are in place, and the run is not started before that.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from plimsoll_contracts.targets import never_in
from plimsoll_worker.addresses import look_up, look_up_all

READY = "guarding"
EVERY_SECONDS = 2
# As long as a pod of the same purpose may live. Somebody removes it long before.
LONGEST_SECONDS = 24 * 60 * 60
RESOLV = Path("/etc/resolv.conf")


def resolvers(text: str) -> set[str]:
    """Where the generator's own lookups go.

    Docker's resolver is on loopback and asks the real ones from inside this very
    network, so those have to be let through too. It lists them in a comment; one it
    asks from the host instead is written host(...).
    """
    found = set(re.findall(r"^nameserver\s+(\S+)", text, re.M))
    for listed in re.findall(r"^# ExtServers: \[(.*)\]", text, re.M):
        found |= {item for item in listed.split() if "(" not in item}
    return {address.split("%", 1)[0] for address in found}


def rules(
    addresses: set[str],
    networks: list[str],
    dns: set[str],
    control: set[tuple[str, int]],
    *,
    version: int,
) -> str:
    """The whole table, replaced at once: there is no moment without one.

    A target is open on every port, because its owner permitted it. The control plane and
    the object store are open on their own port only."""

    def mine(values: set[str]) -> list[str]:
        return sorted(v for v in values if ipaddress.ip_network(v, strict=False).version == version)

    lines = [
        "*filter",
        ":INPUT ACCEPT [0:0]",
        ":FORWARD DROP [0:0]",
        ":OUTPUT DROP [0:0]",
        "-A OUTPUT -o lo -j ACCEPT",
    ]
    for address in mine(dns):
        for protocol in ("udp", "tcp"):
            lines.append(f"-A OUTPUT -d {address} -p {protocol} --dport 53 -j ACCEPT")
    for address, port in sorted(control):
        if mine({address}):
            lines.append(f"-A OUTPUT -d {address} -p tcp --dport {port} -j ACCEPT")
    # Before the networks they are in. What is named above is this installation's own.
    never = {closed for network in mine(set(networks)) for closed in never_in(network)}
    lines += [f"-A OUTPUT -d {closed} -j REJECT" for closed in sorted(never)]
    lines += [f"-A OUTPUT -d {target} -j ACCEPT" for target in mine(addresses | set(networks))]
    # Refused at once and not left to time out: a plan that goes where it may not
    # should say so, and not look like a slow target.
    lines += ["-A OUTPUT -j REJECT", "COMMIT", ""]
    return "\n".join(lines)


def apply(table: str, *, version: int) -> None:
    command = "iptables-restore" if version == 4 else "ip6tables-restore"
    subprocess.run([command], input=table, text=True, check=True, capture_output=True)  # noqa: S603


def _has_ipv6() -> bool:
    try:
        return bool(Path("/proc/net/if_inet6").read_text().strip())
    except OSError:
        return False


def main() -> int:
    asked = json.loads(os.environ["PLIMSOLL_GUARD"])
    versions = (4, 6) if _has_ipv6() else (4,)
    known: set[str] = set()
    control: set[tuple[str, int]] = set()
    applied: tuple[set[str], set[tuple[str, int]], set[str]] | None = None
    ends = time.monotonic() + LONGEST_SECONDS
    while time.monotonic() < ends:
        # Added to and never taken from. An address a name has stopped giving is one
        # the generator may still be holding a connection to.
        known |= look_up_all(asked["hosts"])
        control |= {(found, port) for host, port in asked["control"] for found in look_up(host)}
        dns = resolvers(RESOLV.read_text())
        if applied != (known, control, dns):
            try:
                for version in versions:
                    table = rules(known, asked["networks"], dns, control, version=version)
                    apply(table, version=version)
            except (subprocess.CalledProcessError, OSError) as exc:
                print(f"failed: {getattr(exc, 'stderr', None) or exc}", flush=True)
                return 1
            if applied is None:
                print(READY, flush=True)
            applied = (set(known), set(control), dns)
        time.sleep(EVERY_SECONDS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
