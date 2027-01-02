"""What a result is a result of: a transaction, a request, or a step of one."""

from plimsoll_agent.aggregation import Folder
from plimsoll_agent.jtl import JtlReader
from plimsoll_agent.transactions import Transactions
from plimsoll_contracts.jmx import parse_plan

HEAD = "timeStamp,elapsed,label,responseCode,responseMessage,threadName,success,bytes,allThreads\n"
SUM = '"Number of samples in transaction : 2, number of failing samples : 0"'


def _row(
    label: str, *, sum_of: bool = False, at: int = 0, took: int = 80, by: str = "Shoppers 1-1"
) -> str:
    said = SUM if sum_of else "OK"
    return f"{1800000000000 + at},{took},{label},200,{said},{by},true,10,1\n"


def _counted(requests: list[str], *rows: str) -> dict[str, tuple[bool, int]]:
    """By name: whether it is a transaction, and how many."""
    folder, transactions = Folder("run", 0), Transactions(requests)
    for sample in JtlReader().feed(HEAD + "".join(rows)):
        if (counted := transactions.told_apart(sample)) is not None:
            folder.record(counted)
    return {item.transaction: (item.controller, item.count) for item in folder.drain_all()}


def test_one_that_is_called_as_a_request_is_told_apart_from_it() -> None:
    rows = (_row("Buy"), _row("Buy", sum_of=True), _row("Buy"), _row("Buy", sum_of=True))
    assert _counted(["Buy"], *rows) == {"Buy": (False, 2), "Buy (group)": (True, 2)}
    # With a name of its own it keeps it.
    assert _counted(["Pay"], _row("Pay"), _row("Buy", sum_of=True)) == {
        "Pay": (False, 1),
        "Buy": (True, 1),
    }


def test_the_steps_of_a_request_are_not_requests() -> None:
    other = "Shoppers 1-2"
    rows = (
        _row("Buy", sum_of=True),
        _row("Pay", took=80),
        _row("Pay-0", took=30),
        # Another user writes at the same moment.
        _row("Pay", by=other),
        _row("Pay-1", at=30, took=50),
        _row("Pay-1-0", at=30, took=10),
        _row("Pay-0", by=other),
        # A picture that is fetched beside the others and was sent on itself.
        _row("Pay-0", by="ResDownload-Thread-7"),
        # Of nothing that this user asked for.
        _row("Look-1", at=90),
    )
    assert _counted(["Pay"], *rows) == {
        "Buy": (True, 1),
        "Pay": (False, 2),
        "Look-1": (False, 1),
    }


def test_a_request_that_is_called_like_a_step_is_one() -> None:
    """It begins when the one before it is over. A step begins sooner."""
    rows = (_row("Page"), _row("Page-0", took=80), _row("Page-1", at=80), _row("Page-2", at=160))
    assert _counted(["Page", "Page-1", "Page-2"], *rows) == {
        "Page": (False, 1),
        "Page-1": (False, 1),
        "Page-2": (False, 1),
    }
    assert set(_counted(["Page", "Page-${n}"], *rows)) == {"Page", "Page-1", "Page-2"}
    # And its own step is not.
    steps = (_row("Page"), _row("Page-0"), _row("Page-1", at=20, took=60))
    assert _counted(["Page", "Page-1"], *steps) == {"Page": (False, 1)}


PLAN = """<jmeterTestPlan><hashTree>
<TransactionController testclass="TransactionController" testname="Buy"/>
<hashTree><HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="Pay"/><hashTree/>
<HTTPSamplerProxy testclass="HTTPSamplerProxy" testname="Off" enabled="false"/><hashTree/>
<DebugSampler testclass="DebugSampler" testname="Look"/><hashTree/></hashTree>
</hashTree></jmeterTestPlan>"""


def test_the_plan_says_what_its_requests_are_called() -> None:
    assert parse_plan(PLAN).requests == ["Look", "Pay"]


def test_who_prepares_is_known_by_the_group() -> None:
    told = Transactions(["Buy"], ["Prepare the shop"])
    rows = (_row("Buy", by="Prepare the shop 1-1"), _row("Buy", by="Shoppers 1-1"))
    found = [told.told_apart(sample) for sample in JtlReader().feed(HEAD + "".join(rows))]
    assert [sample is not None and sample.aside for sample in found] == [True, False]
