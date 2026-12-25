"""What a run was given does not come back out in what it leaves."""

import pytest

from plimsoll_agent.scrub import Scrubber

SCRUBBER = Scrubber(
    {"TOKEN": "s3cret/tok en+", "LONGER": "s3cret/tok en+tail", "HOST": "shop.test", "N": "12"},
    known=["shop.test"],
)


def test_a_value_becomes_its_name() -> None:
    assert SCRUBBER.text("Bearer s3cret/tok en+ refused") == "Bearer [TOKEN] refused"


@pytest.mark.parametrize(
    "sent", ["s3cret%2Ftok%20en%2B", "s3cret/tok%20en%2B", "s3cret%2Ftok+en%2B"]
)
def test_as_a_url_would_carry_it(sent: str) -> None:
    clean = SCRUBBER.text(f"https://shop.test/?t={sent}&n=12")
    assert clean == "https://shop.test/?t=[TOKEN]&n=12"


def test_one_value_inside_another_leaves_nothing_behind() -> None:
    assert SCRUBBER.text("s3cret/tok en+tail") == "[LONGER]"


@pytest.mark.parametrize("size", [1, 2, 7, 13, 19, 64, 10_000])
def test_wherever_a_read_happens_to_end(size: int) -> None:
    data = b"a,s3cret/tok en+,s3cret/tok en+tail,s3cret/tok,\xff\xfe\n" * 20
    pieces = (data[at : at + size] for at in range(0, len(data), size))
    assert b"".join(SCRUBBER.stream(pieces)) == b"a,[TOKEN],[LONGER],s3cret/tok,\xff\xfe\n" * 20


def test_with_nothing_to_hide_nothing_changes() -> None:
    nothing = Scrubber({"N": "1"})
    assert not nothing
    assert nothing.text("1 of 1") == "1 of 1"
    assert b"".join(nothing.stream([b"1", b"1"])) == b"11"
