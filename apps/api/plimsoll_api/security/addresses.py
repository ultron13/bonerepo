"""Whether an address is somewhere on the internet, and not near this process.

Asked of wherever a customer may send the control plane: a webhook, a repository, a sign-in
provider, a place for results.
"""

from __future__ import annotations

import ipaddress

from plimsoll_contracts.targets import is_blocked

Address = ipaddress.IPv4Address | ipaddress.IPv6Address

NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _inside(address: Address) -> ipaddress.IPv4Address | None:
    """The one that is reached by way of this one."""
    if isinstance(address, ipaddress.IPv4Address):
        return None
    if address in NAT64:
        return ipaddress.IPv4Address(int(address) & 0xFFFF_FFFF)
    return address.ipv4_mapped or address.sixtofour


def is_public(address: Address) -> bool:
    """Loopback and link-local have the places where a cloud hands out credentials, and the
    private ranges are the network that this is installed in. What is written as one of the
    new addresses may be one of the old ones."""
    if (inside := _inside(address)) is not None and not is_public(inside):
        return False
    return address.is_global and not address.is_multicast and not is_blocked(str(address))
