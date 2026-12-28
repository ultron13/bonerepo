"""Which results are requests, and which only sum up requests that are listed beside them.

JMeter says of a transaction that it is one, and not which kind. As it comes, a
Transaction Controller writes a result beside those of the requests in it, and counting
both counts them twice. With "Generate parent sample" ticked it writes the one and leaves
the others out, and then it is all there is: left out as well, a transaction that always
fails would be in no error rate. Only the plan says which it is.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import replace

from plimsoll_agent.jtl import Sample

# A name that is put together while the plan runs can be anything where the variable was.
WRITTEN_IN = re.compile(r"\$\{[^}]*\}")
# What a sum is called whose name a request has as well. As one, they would be two
# results for each request, half of them of something else.
AS_A_GROUP = "{} (group)"


def _called(names: Iterable[str]) -> Callable[[str], bool]:
    exact = {name for name in names if "${" not in name}
    patterns = [
        re.compile(".*".join(map(re.escape, WRITTEN_IN.split(name))), re.DOTALL)
        for name in names
        if "${" in name
    ]
    return lambda label: label in exact or any(item.fullmatch(label) for item in patterns)


class Transactions:
    def __init__(self, parents: Iterable[str] = (), requests: Iterable[str] = ()) -> None:
        self._stands_for_its_requests = _called(list(parents))
        self._requests = set(requests)

    def told_apart(self, sample: Sample) -> Sample:
        if not sample.controller:
            return sample
        label = sample.label.strip()
        if self._stands_for_its_requests(label):
            return replace(sample, controller=False)
        if label in self._requests:
            return replace(sample, label=AS_A_GROUP.format(label))
        return sample
