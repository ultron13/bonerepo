"""A transaction is not the request that it is called after."""

from plimsoll_agent.aggregation import Folder
from plimsoll_agent.jtl import JtlReader
from plimsoll_agent.transactions import Transactions
from plimsoll_contracts.jmx import parse_plan

HEAD = "timeStamp,elapsed,label,responseCode,responseMessage,threadName,success,bytes,allThreads\n"
SUM = '"Number of samples in transaction : 2, number of failing samples : 0"'


def _row(label: str, *, sum_of: bool = False) -> str:
    return f"1800000000000,80,{label},200,{SUM if sum_of else 'OK'},Shoppers 1-1,true,10,1\n"


def _counted(requests: list[str], *rows: str) -> dict[str, tuple[bool, int]]:
    """By name: whether it is a transaction, and how many."""
    folder, transactions = Folder("run", 0), Transactions(requests)
    for sample in JtlReader().feed(HEAD + "".join(rows)):
        folder.record(transactions.told_apart(sample))
    return {item.transaction: (item.controller, item.count) for item in folder.drain_all()}


def test_one_that_is_called_as_a_request_is_told_apart_from_it() -> None:
    rows = (_row("Buy"), _row("Buy", sum_of=True), _row("Buy"), _row("Buy", sum_of=True))
    assert _counted(["Buy"], *rows) == {"Buy": (False, 2), "Buy (group)": (True, 2)}
    # With a name of its own it keeps it.
    assert _counted(["Pay"], _row("Pay"), _row("Buy", sum_of=True)) == {
        "Pay": (False, 1),
        "Buy": (True, 1),
    }


PLAN = """<jmeterTestPlan><hashTree>
<TransactionController testclass="TransactionController" testname="Buy"/>
<hashTree><HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="Pay"/><hashTree/>
<HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="Off" enabled="false"/><hashTree/>
<DebugSampler testclass="DebugSampler" testname="Look"/><hashTree/></hashTree>
</hashTree></jmeterTestPlan>"""


def test_the_plan_says_what_its_requests_are_called() -> None:
    assert parse_plan(PLAN).requests == ["Look", "Pay"]
