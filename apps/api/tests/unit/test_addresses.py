"""What counts as somewhere on the internet, for whatever a customer points us at."""

import ipaddress
import socket
from typing import Any

import pytest

from plimsoll_api.git import client as git
from plimsoll_api.security.addresses import is_public
from plimsoll_api.security.webhooks import WebhookRefused, resolved_targets

NOT_PUBLIC = [
    "10.0.0.5",
    "169.254.169.254",
    "100.100.100.200",
    # Public to look at, and Azure's own host.
    "168.63.129.16",
    "::ffff:10.0.0.5",
    # Through NAT64, and as 6to4.
    "64:ff9b::a9fe:a9fe",
    "64:ff9b::a00:5",
    "2002:a00:5::1",
    "224.0.0.1",
    "fd00::1",
]
PUBLIC = ["1.1.1.1", "2606:4700:4700::1111", "64:ff9b::101:101"]


@pytest.mark.parametrize("address", NOT_PUBLIC + PUBLIC)
def test_an_address(address: str) -> None:
    assert is_public(ipaddress.ip_address(address)) is (address in PUBLIC)


@pytest.mark.parametrize("address", NOT_PUBLIC + PUBLIC)
async def test_git_and_webhooks_ask_the_same(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git asked less, and went where a webhook may not."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET

    def found(*_: Any, **__: Any) -> list[Any]:
        return [(family, socket.SOCK_STREAM, 6, "", (address, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", found)
    if address in PUBLIC:
        assert resolved_targets("https://x.example/") == [address]
        assert await git._check_destination("https://x.example/plans.git") == [address]
    else:
        with pytest.raises(WebhookRefused):
            resolved_targets("https://x.example/")
        with pytest.raises(git.GitError, match="private address"):
            await git._check_destination("https://x.example/plans.git")
