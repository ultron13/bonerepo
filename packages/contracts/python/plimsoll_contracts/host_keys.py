"""By which key an SSH server shows that it is the one meant."""

from __future__ import annotations

import base64
import binascii
import hashlib
import struct
from itertools import pairwise

# More than any server has. GitHub has three.
MOST = 20


def read(text: str) -> list[str]:
    """The keys in lines as `known_hosts` has them, as `ssh-keyscan` prints them, or as a
    Git host publishes them, with the name of the host or without it.

    Each as "type key". The name is dropped, because a stored key belongs to one host and
    the keys are only ever shown to that one.
    """
    found: list[str] = []
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        if words[0].startswith("@"):
            raise ValueError("a line that begins with @ is not a server's key")
        key = next(
            (f"{kind} {blob}" for kind, blob in pairwise(words[:3]) if _is_key(kind, blob)),
            None,
        )
        if key is None:
            raise ValueError(f"this line has no SSH key of a server: {line.strip()[:80]}")
        if key not in found:
            found.append(key)
    if len(found) > MOST:
        raise ValueError(f"no server has more than {MOST} keys")
    return found


def _is_key(kind: str, blob: str) -> bool:
    """A key says its own type in its first bytes, so a cut or mixed up one is noticed."""
    try:
        raw = base64.b64decode(blob, validate=True)
        (length,) = struct.unpack(">I", raw[:4])
    except (binascii.Error, ValueError, struct.error):
        return False
    return raw[4 : 4 + length] == kind.encode() and len(raw) > 4 + length


def fingerprint(key: str) -> str:
    """As `ssh` shows it, and as Git hosts publish it."""
    kind, blob = key.split()
    digest = hashlib.sha256(base64.b64decode(blob)).digest()
    return f"{kind} SHA256:{base64.b64encode(digest).decode().rstrip('=')}"
