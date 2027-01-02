"""What each result that JMeter writes is a result of.

**A transaction.** A Transaction Controller writes one beside those of its requests, and is
left out of the figures for the whole run, or each would count twice. That holds with
"Generate parent sample" ticked as well: JMeter's manual can be read as if the requests were
then left out of the results, and 5.6.3 writes them after the transaction.

**A step of a request.** Where it was sent on to, and what the page consists of, follow the
request as results of their own: "Pay-0", "Pay-1". The request has their time, and their
failure if one matters, so they are not counted. JMeter has a setting to leave them out, and
it would leave out the requests of a parent transaction too.

Tests hold both with JMeter itself: `apps/api/tests/integration/test_honest_verdicts.py`.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import replace

from plimsoll_agent.jtl import Sample

# What a transaction is called whose name a request has as well. As one, each request
# would be two results, half of them the time of something else.
AS_A_GROUP = "{} (group)"

STEPS = re.compile(r"(-[0-9]+)+")

# JMeter calls its threads this that fetch the parts of a page at the same time. What they
# write is always a part of something.
FETCHING = "ResDownload-"

# Users whose last request is remembered. The steps come right after it, so this only has
# to be more than write at the same moment; users who come and go have a new name each.
REMEMBERED = 20_000


class Transactions:
    def __init__(self, requests: Iterable[str] = (), aside: Iterable[str] = ()) -> None:
        self._requests = set(requests)
        # The groups that prepare and clean up.
        self._aside = set(aside)
        # One with a variable in its name can be called anything.
        self._any_name = any("${" in name for name in self._requests)
        # By user: what the last request was called, and when it was over.
        self._last: OrderedDict[str, tuple[str, float]] = OrderedDict()

    def _is_a_step(self, sample: Sample) -> bool:
        if sample.thread.startswith(FETCHING):
            return True
        name, end = self._last.get(sample.thread, ("", 0.0))
        if not name or not sample.label.startswith(name):
            return False
        # A step has steps of its own: "Pay-1-0".
        if not STEPS.fullmatch(sample.label, len(name)):
            return False
        # A plan may have a "Page" and then a "Page-1", which begins when the first is over.
        # Half a millisecond is for what a float makes of whole ones.
        may_be_its_own = self._any_name or sample.label.strip() in self._requests
        return not may_be_its_own or sample.at < end - 0.0005

    def told_apart(self, sample: Sample) -> Sample | None:
        """As it is to be counted, or nothing if it is a step of what was."""
        # JMeter calls a thread "Shoppers 1-57": its group comes first.
        if sample.thread.rpartition(" ")[0].strip() in self._aside:
            sample = replace(sample, aside=True)
        if sample.controller:
            label = sample.label.strip()
            if label in self._requests:
                return replace(sample, label=AS_A_GROUP.format(label))
            return sample
        if self._is_a_step(sample):
            return None
        self._last[sample.thread] = (sample.label, sample.at + sample.elapsed / 1000)
        self._last.move_to_end(sample.thread)
        if len(self._last) > REMEMBERED:
            self._last.popitem(last=False)
        return sample
