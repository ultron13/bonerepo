"""What InfluxDB is told, and by whose arithmetic."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from plimsoll_api.exporting import influx
from plimsoll_contracts.destinations import DestinationInput
from plimsoll_contracts.metrics import new_sketch, to_bytes

AT = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
RUN = influx.RunTags("Check out, fast", "SHOP", "12")


def _row(name: str, *elapsed: int, errors: int = 0, controller: bool = False, late: int = 0) -> Any:
    sketch = new_sketch()
    for value in elapsed:
        sketch.record_value(value)
    return SimpleNamespace(
        time=AT + timedelta(seconds=late),
        entity_id=name,
        sketch=to_bytes(sketch),
        tags={
            "count": len(elapsed),
            "errorCount": errors,
            "total": sum(elapsed),
            "min": min(elapsed),
            "max": max(elapsed),
            "controller": controller,
        },
    )


def _read(line: str) -> tuple[str, dict[str, str], dict[str, float], int]:
    head, fields, at = re.split(r"(?<!\\) ", line)
    measurement, *tags = re.split(r"(?<!\\),", head)
    named = dict(re.split(r"(?<!\\)=", tag, maxsplit=1) for tag in tags)
    held = {key: float(value) for key, value in (item.split("=") for item in fields.split(","))}
    return measurement, named, held, int(at)


def test_the_whole_is_merged_and_not_averaged() -> None:
    """99 fast requests and one slow transaction of its own. The average of the two
    95th percentiles is 5005 ms. Nineteen of twenty took 10."""
    rows = [_row("Fast", *[10] * 99), _row("Slow", 10_000, errors=1)]
    read = [_read(line) for line in influx.window_lines(RUN, rows)]
    [(name, tags, fields, at)] = [r for r in read if r[1]["transaction"] == "all"]
    assert (name, at) == ("jmeter", int(AT.timestamp() * 1000))
    assert tags["application"] == r"Check\ out\,\ fast"
    assert (tags["run"], tags["statut"]) == ("12", "all")
    assert (fields["count"], fields["countError"], fields["hit"]) == (100, 1, 100)
    assert (fields["pct95.0"], fields["max"], fields["min"]) == (10, 10_000, 10)
    slow = {r[1]["statut"]: r[2] for r in read if r[1]["transaction"] == "Slow"}
    assert (slow["ok"]["count"], slow["ko"]["count"]) == (0, 1)


def test_a_controller_is_shown_and_not_counted_twice() -> None:
    rows = [_row("Pay", 10, 20), _row("Journey", 30, controller=True), _row("Pay", 5, late=5)]
    read = [_read(line) for line in influx.window_lines(RUN, rows)]
    whole = [r[2]["count"] for r in read if r[1]["transaction"] == "all"]
    assert whole == [2, 1]
    assert any(r[1]["transaction"] == "Journey" for r in read)


def test_a_group_alone_in_its_window_is_still_not_a_request() -> None:
    """The last group of a run can begin in a window that none of its requests did. It
    was counted, and Grafana had one request more than anybody else."""
    rows = [_row("Pay", 10, 20), _row("Journey", 30, controller=True, late=5)]
    read = [_read(line) for line in influx.window_lines(RUN, rows)]
    whole = [r[2] for r in read if r[1]["transaction"] == "all"]
    assert [fields["count"] for fields in whole] == [2, 0]
    # No requests did not take no time.
    assert "pct95.0" not in whole[1]

    # Unless groups are all that the plan reports.
    only = influx.window_lines(RUN, rows[1:], only_controllers=True)
    assert [r[2]["count"] for r in map(_read, only) if r[1]["transaction"] == "all"] == [1]


def test_a_name_cannot_write_a_line_of_its_own() -> None:
    [line] = [
        line
        for line in influx.window_lines(RUN, [_row("a\njmeter,run=9 count=1", 1)])
        if "statut=ok" in line
    ]
    assert "\n" not in line
    assert _read(line)[1]["transaction"] == r"a\ jmeter\,run\=9\ count\=1"
    event = influx.event_line(RUN, "ended", 'said "no"\\\nx', AT)
    assert event.split(" text=")[1].startswith(r'"said \"no\"\\ x"')


@pytest.mark.parametrize(
    ("url", "wrong"),
    [
        ("https://influx.test/api/v2/write?org=a", "which bucket"),
        ("https://influx.test/write", "which database"),
        ("https://influx.test/", "takes writes"),
        ("https://influx.test/write?db=a&u=b&p=c", "password"),
        ("https://me:secret@influx.test/write?db=a", "password"),
        ("ftp://influx.test/write?db=a", "https"),
    ],
)
def test_an_address_that_would_not_work_is_refused(url: str, wrong: str) -> None:
    with pytest.raises(ValidationError, match=wrong):
        DestinationInput(name="x", url=url)


async def test_it_connects_to_the_address_it_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401 if len(seen) > 1 else 204, text="internal-secret")

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **given: real(transport=httpx.MockTransport(answer), **given),
    )
    monkeypatch.setattr(influx, "resolved_targets", lambda url, **_: ["203.0.113.9"])
    url = "https://influx.test/api/v2/write?org=a&bucket=b&precision=ns"
    await influx.send(url, "tok", ["line"], allow_private=False)
    [sent] = seen
    assert (sent.url.host, sent.headers["host"]) == ("203.0.113.9", "influx.test")
    assert sent.extensions["sni_hostname"] == "influx.test"
    assert sent.url.params.get_list("precision") == ["ms"]
    assert sent.headers["authorization"] == "Token tok"
    # What it says is not repeated: at a wrong address it is somebody else's.
    with pytest.raises(influx.ExportFailed, match="refused the token") as failed:
        await influx.send(url, "tok", ["line"], allow_private=False)
    assert "internal-secret" not in str(failed.value)
