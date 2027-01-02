"""Reading a file another process is still appending to."""

import random
import time

from plimsoll_agent.jtl import JtlReader

HEADER = "timeStamp,elapsed,label,responseCode,responseMessage,success\n"


def test_a_complete_file_yields_every_sample() -> None:
    reader = JtlReader()
    rows = HEADER + "1787217508062,145,Browse,200,OK,true\n1787217508200,90,Checkout,200,OK,true\n"
    samples = list(reader.feed(rows))
    assert [s.label for s in samples] == ["Browse", "Checkout"]
    assert samples[0].elapsed == 145
    assert samples[0].at == 1787217508.062


def test_a_partial_line_is_held_until_it_completes() -> None:
    """JMeter appends as it goes, so a read lands mid-line. Parsing the half
    would invent a sample that never happened."""
    reader = JtlReader()
    assert list(reader.feed(HEADER + "1787217508062,145,Bro")) == []
    samples = list(reader.feed("wse,200,OK,true\n"))
    assert [s.label for s in samples] == ["Browse"]
    assert samples[0].elapsed == 145


def test_the_header_is_read_once_and_not_treated_as_a_sample() -> None:
    reader = JtlReader()
    assert list(reader.feed(HEADER)) == []
    assert [s.label for s in reader.feed("1787217508062,10,A,200,OK,true\n")] == ["A"]


def test_a_failed_sample_is_read_as_failed() -> None:
    reader = JtlReader()
    list(reader.feed(HEADER))
    sample = next(iter(reader.feed("1787217508062,3000,Checkout,500,Server Error,false\n")))
    assert sample.success is False
    assert sample.response_code == "500"
    assert sample.message == "Server Error"


def test_a_malformed_row_is_skipped_rather_than_guessed_at() -> None:
    """The complete JTL reaches object storage regardless, so dropping a torn
    row here loses nothing that cannot be recovered later."""
    reader = JtlReader()
    list(reader.feed(HEADER))
    samples = list(
        reader.feed("not-a-timestamp,10,A,200,OK,true\n1787217508062,20,B,200,OK,true\n")
    )
    assert [s.label for s in samples] == ["B"]


def test_columns_are_read_by_name_not_position() -> None:
    """The JMeter column set is configurable; a positional read would parse a
    reordered file into confident nonsense."""
    reader = JtlReader()
    list(reader.feed("label,success,elapsed,timeStamp\n"))
    sample = next(iter(reader.feed("Browse,true,42,1787217508062\n")))
    assert sample.label == "Browse"
    assert sample.elapsed == 42


CONTROLLER = (
    "timeStamp,elapsed,label,responseCode,responseMessage,success\n"
    "1000,120,Browse,200,OK,true\n"
    '1000,240,Checkout,500,"line one\nline two",false\n'
    '1000,360,Journey,,"Number of samples in transaction : 2, '
    'number of failing samples : 1",false\n'
)


def test_a_transaction_controller_is_told_apart_from_a_request() -> None:
    samples = list(JtlReader().feed(CONTROLLER))
    assert [(item.label, item.controller) for item in samples] == [
        ("Browse", False),
        ("Checkout", False),
        ("Journey", True),
    ]


def test_a_read_that_ends_anywhere_reads_the_same() -> None:
    """Including inside a quoted message that has a line break in it."""
    whole = list(JtlReader().feed(CONTROLLER))
    for cut in range(len(CONTROLLER)):
        reader = JtlReader()
        parts = [*reader.feed(CONTROLLER[:cut]), *reader.feed(CONTROLLER[cut:])]
        assert parts == whole, cut


def test_how_many_users_were_running_is_read_where_it_is_said() -> None:
    header = "timeStamp,elapsed,label,success,allThreads"
    found = list(JtlReader().feed(f"{header}\n1,5,a,true,12\n1,5,a,true,\n"))
    assert [sample.users for sample in found] == [12, None]


def test_a_thread_is_named_for_its_user() -> None:
    head = "timeStamp,elapsed,label,success,threadName\n"
    rows = "".join(
        f"1000,5,A,true,{name}\n" for name in ("Shoppers 1-57", "a-b 2-3", "Main", "x-²", "")
    )
    assert [sample.user for sample in JtlReader().feed(head + rows)] == [57, 3, None, None, None]


def test_an_assertion_that_quotes_a_whole_answer_is_read() -> None:
    """Python refuses more than 128 KiB unless told otherwise, and nothing after it was read."""
    reader = JtlReader()
    list(reader.feed(HEADER.replace("success", "success,failureMessage")))
    long = f'1787217508062,5,Buy,200,OK,false,"Expected to contain /{"x" * 1_000_000}/"\n'
    rows = long + "1787217508070,5,Buy,200,OK,true,\n"
    # In pieces, as it arrives.
    pieces = [rows[start : start + 300_000] for start in range(0, len(rows), 300_000)]
    assert [s.success for piece in pieces for s in reader.feed(piece)] == [False, True]


def test_wherever_a_read_ends() -> None:
    """The same rows come out, with quotes, line breaks and quotes inside quotes."""
    messages = ["OK", '"a\nb"', '"say ""no""\n\n"', '""""', '"x\n""\ny"', ""]
    rows = [f"{1787217508062 + n},{n},L{n},200,{messages[n % 6]},true\n" for n in range(60)]
    text = HEADER + "".join(rows)
    expected = [(f"L{n}", n) for n in range(60)]
    chance = random.Random(7)  # noqa: S311
    for _ in range(200):
        reader, found, at = JtlReader(), [], 0
        while at < len(text):
            size = chance.choice([1, 2, 5, 40, 400])
            found += [(s.label, s.elapsed) for s in reader.feed(text[at : at + size])]
            at += size
        assert found == expected


def test_a_page_of_many_lines_is_read_once() -> None:
    """It took a minute, which is longer than the last read may take."""
    page = ("x" * 40 + "\n") * 5_000
    row = f'1787217508062,5,Buy,500,"{page}",false\n'
    reader = JtlReader()
    began = time.process_time()
    found = list(reader.feed(HEADER + row * 50 + row[: len(row) // 2]))
    for _ in range(50):
        found += list(reader.feed("more\n" * 1_000))
    assert len(found) == 50
    assert time.process_time() - began < 5
