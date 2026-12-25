"""Taking stored values back out of what a run leaves behind.

The engine is no longer told them where it writes things down, but a plan may:
in a query string, which is a column of the results, or in a message its own
script logs. Anybody who may read a run may read its files, and that is far more
people than may see a credential -- which is nobody.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from urllib.parse import quote, quote_plus

# A variable may hold "1" or "eu". Taking those out would leave a file full of
# holes, and something that short was never keeping anything out.
SHORTEST = 4


class Scrubber:
    """Replaces each value with the name it was stored under, in brackets."""

    def __init__(self, variables: dict[str, str], *, known: Iterable[str] = ()) -> None:
        """`known` is what the run says openly in any case: the hosts it tests."""
        spare = {value.lower() for value in known}
        self._names: dict[bytes, bytes] = {}
        for name, value in sorted(variables.items()):
            if len(value) < SHORTEST or value.lower() in spare:
                continue
            for form in (value, quote(value, safe=""), quote(value), quote_plus(value)):
                self._names.setdefault(form.encode(), f"[{name}]".encode())
        # Longest first, so that a value inside another does not leave its tail.
        forms = sorted(self._names, key=len, reverse=True)
        self._longest = len(forms[0]) if forms else 0
        self._pattern = re.compile(b"|".join(map(re.escape, forms))) if forms else None

    def __bool__(self) -> bool:
        return self._pattern is not None

    def text(self, value: str) -> str:
        if self._pattern is None:
            return value
        clean = self._pattern.sub(self._name, value.encode(errors="surrogateescape"))
        return clean.decode(errors="surrogateescape")

    def stream(self, chunks: Iterable[bytes]) -> Iterator[bytes]:
        """The same for a file too large to hold, with a value that falls across
        two reads still found."""
        if self._pattern is None:
            yield from chunks
            return
        held = b""
        for chunk in chunks:
            held += chunk
            clean, held = self._take(held, len(held) - self._longest + 1)
            yield clean
        yield self._take(held, len(held))[0]

    def _take(self, data: bytes, settled: int) -> tuple[bytes, bytes]:
        """What can be let go, and what must wait for more. A match that starts
        before `settled` cannot turn into a longer one."""
        assert self._pattern is not None
        settled = max(settled, 0)
        parts: list[bytes] = []
        at = 0
        for match in self._pattern.finditer(data):
            if match.start() >= settled:
                break
            parts += [data[at : match.start()], self._name(match)]
            at = match.end()
        end = max(at, settled)
        parts.append(data[at:end])
        return b"".join(parts), data[end:]

    def _name(self, match: re.Match[bytes]) -> bytes:
        return self._names[match.group()]
