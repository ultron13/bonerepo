"""What time the control plane has.

Windows from several generators are laid over each other by their time, and rates are
taken from the first request to the last. A generator whose clock is an hour off would
make a one-minute run last an hour. So its times are moved to the control plane's before
anything is made of them, by one amount for the whole run: an amount that changed would
count some seconds twice and others never.
"""

from __future__ import annotations

import time

# Less than this is the network and not the clock.
WORTH_CORRECTING_SECONDS = 1.0
# An answer that took longer says too little about when it was given.
PROMPT_SECONDS = 1.0


class Clock:
    def __init__(self) -> None:
        self._best: tuple[float, float] | None = None
        self._from: float | None = None
        self._moved = 0.0
        self.correction = 0.0

    def heard(self, server: float, took: float) -> None:
        """It was `server` there at some moment within the last `took` seconds."""
        offset = server + took / 2 - time.time()
        if self._best is None or took < self._best[0]:
            self._best = (took, offset)
        if took > PROMPT_SECONDS:
            return
        if self._from is None:
            self._from = offset
        self._moved = max(self._moved, abs(offset - self._from))

    def settle(self) -> None:
        """Before the load begins. From here on it is one clock, right or wrong."""
        if self._best is not None:
            took, offset = self._best
            if abs(offset) > max(WORTH_CORRECTING_SECONDS, took):
                self.correction = offset
        self._from, self._moved = None, 0.0

    def now(self) -> float:
        return time.time() + self.correction

    def report(self) -> dict[str, float]:
        return {"clock_correction": self.correction, "clock_moved": self._moved}
