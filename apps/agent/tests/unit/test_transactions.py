"""A transaction that stands for its requests is one. One beside them is a sum."""

import pytest

from plimsoll_agent.aggregation import Folder
from plimsoll_agent.errors import ErrorFolder
from plimsoll_agent.jtl import JtlReader
from plimsoll_agent.transactions import Transactions
from plimsoll_contracts.jmx import parse_plan

HEAD = "timeStamp,elapsed,label,responseCode,responseMessage,threadName,success,bytes,allThreads\n"
SUM = '"Number of samples in transaction : 2, number of failing samples : 1"'


def _row(label: str, *, ok: bool = True, sum_of: bool = False, at: int = 1_800_000_000_000) -> str:
    said = SUM if sum_of else "OK"
    return f"{at},80,{label},{200 if ok else 500},{said},Shoppers 1-1,{str(ok).lower()},10,1\n"


def _counted(transactions: Transactions, *rows: str) -> dict[str, tuple[bool, int, int]]:
    """By name: whether it is a sum, how many, and how many failed."""
    folder = Folder("run", 0)
    for sample in JtlReader().feed(HEAD + "".join(rows)):
        folder.record(transactions.told_apart(sample))
    return {
        item.transaction: (item.controller, item.count, item.error_count)
        for item in folder.drain_all()
    }


def test_one_in_place_of_its_requests_counts_with_what_fails_in_it() -> None:
    """Left out, a purchase that always fails would be in no error rate."""
    rows = (_row("Browse"), _row("Buy", ok=False, sum_of=True))
    told = Transactions(parents=["Buy"], requests=["Browse", "Pay"])
    assert _counted(told, *rows) == {"Browse": (False, 1, 0), "Buy": (False, 1, 1)}
    # Beside its requests it is a sum, and counting it as well would count them twice.
    assert _counted(Transactions(requests=["Browse", "Pay"]), *rows)["Buy"] == (True, 1, 1)


def test_its_failures_are_among_the_errors() -> None:
    [sample] = JtlReader().feed(HEAD + _row("Buy", ok=False, sum_of=True))
    for told, expected in ((Transactions(["Buy"]), 1), (Transactions(), 0)):
        faults = ErrorFolder()
        faults.record(told.told_apart(sample))
        assert len(faults.drain()) == expected


def test_a_sum_that_is_called_as_a_request_is_told_apart_from_it() -> None:
    """As one, each request would be two, and half of them the time of something else."""
    rows = (_row("Buy"), _row("Buy", sum_of=True), _row("Buy"), _row("Buy", sum_of=True))
    assert _counted(Transactions(requests=["Buy"]), *rows) == {
        "Buy": (False, 2, 0),
        "Buy (group)": (True, 2, 0),
    }


@pytest.mark.parametrize(
    ("named", "label", "stands"),
    [
        ("Buy ${item}", "Buy lamp", True),
        ("${__P(step)}", "Anything", True),
        ("Buy (${item})", "Buy (lamp)", True),
        ("Buy ${item}", "Browse lamp", False),
        ("Buy.", "Buyx", False),
    ],
)
def test_a_name_that_the_run_puts_together(named: str, label: str, stands: bool) -> None:
    [(is_sum, _, _)] = _counted(Transactions([named]), _row(label, sum_of=True)).values()
    assert is_sum is not stands


PLAN = """<jmeterTestPlan><hashTree>
<TransactionController testclass="TransactionController" testname="Buy">
  <boolProp name="TransactionController.parent">{parent}</boolProp></TransactionController>
<hashTree><HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="Pay"/><hashTree/>
<DebugSampler testclass="DebugSampler" testname="Look"/><hashTree/></hashTree>
<TransactionController testclass="TransactionController" testname="Off" enabled="false">
  <boolProp name="TransactionController.parent">true</boolProp></TransactionController>
<hashTree/></hashTree></jmeterTestPlan>"""


def test_the_plan_says_which_it_is() -> None:
    ticked, plain = (parse_plan(PLAN.replace("{parent}", it)) for it in ("true", "false"))
    assert ticked.parent_transactions == ["Buy"] and plain.parent_transactions == []
    assert ticked.requests == plain.requests == ["Look", "Pay"]
