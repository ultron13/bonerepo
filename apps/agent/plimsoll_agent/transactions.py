"""Telling a transaction from the requests in it.

A Transaction Controller writes a result beside those of its requests, and is left out of
the figures for the whole run, or each would count twice. That holds with "Generate parent
sample" ticked as well: JMeter's manual can be read as if the requests were then left out
of the results, and 5.6.3 writes them after the transaction. A test holds that, with JMeter
itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from plimsoll_agent.jtl import Sample

# What a transaction is called whose name a request has as well. As one, each request
# would be two results, half of them the time of something else.
AS_A_GROUP = "{} (group)"


class Transactions:
    def __init__(self, requests: Iterable[str] = ()) -> None:
        self._requests = set(requests)

    def told_apart(self, sample: Sample) -> Sample:
        label = sample.label.strip()
        if sample.controller and label in self._requests:
            return replace(sample, label=AS_A_GROUP.format(label))
        return sample
