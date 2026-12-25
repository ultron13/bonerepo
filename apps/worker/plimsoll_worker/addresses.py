"""Names to addresses, for whatever keeps a run to them."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable

from plimsoll_contracts.targets import is_blocked


def look_up(host: str) -> set[str]:
    """Every address of it that may be a target. None is an answer, and so is a name
    that does not exist: an organisation may permit hosts that are not there yet."""
    try:
        found = {str(entry[4][0]).split("%", 1)[0] for entry in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return set()
    plain = {str(ipaddress.ip_address(address)) for address in found}
    # A name in somebody else's hands can be pointed at this machine, or at the
    # service that hands out its cloud's credentials.
    return {address for address in plain if not is_blocked(address)}


def look_up_all(hosts: Iterable[str]) -> set[str]:
    return {address for host in hosts for address in look_up(host)}
