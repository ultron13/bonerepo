"""Results as InfluxDB takes them, under the names JMeter's own listener uses.

So a Grafana dashboard made for JMeter finds the fields it looks for. One thing
differs, and is the point: JMeter's listener runs in every generator, and each
writes a percentile of what it alone saw. These come off the merged sketch
(ADR-0004), for one window and one transaction.

Two things a JMeter dashboard may ask for are not here, because a window does not
hold them: percentiles of the successes alone, and thread counts.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from plimsoll_api.security.webhooks import WebhookRefused, address_url, resolved_targets
from plimsoll_contracts.metrics import from_bytes, new_sketch, percentile

MEASUREMENT = "jmeter"
EVENTS = "events"
OVERALL = "all"
PERCENTILES = (50.0, 90.0, 95.0, 99.0)
TIMEOUT_SECONDS = 10.0
LINES_AT_ONCE = 5000


class ExportFailed(Exception):
    """What an administrator can do something about, in words for them."""


@dataclass(frozen=True)
class RunTags:
    """What says whose numbers these are. The run is a tag because two runs of one
    test would otherwise be one line on a graph."""

    application: str
    project: str
    run: str


def _tag(value: str) -> str:
    """A line break would begin a line of somebody else's choosing."""
    flat = " ".join(value.split()) or "-"
    for special in ("\\", ",", "=", " "):
        flat = flat.replace(special, f"\\{special}")
    return flat


def _text(value: str) -> str:
    flat = " ".join(value.split()).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{flat}"'


def _line(measurement: str, tags: dict[str, str], fields: dict[str, Any], at: datetime) -> str:
    named = "".join(f",{key}={_tag(value)}" for key, value in tags.items())
    # Every number a float, as JMeter writes them: a field has one type for ever.
    held = ",".join(
        f"{key}={_text(value) if isinstance(value, str) else float(value)}"
        for key, value in fields.items()
    )
    return f"{measurement}{named} {held} {int(at.timestamp() * 1000)}"


def window_lines(
    run: RunTags, rows: Iterable[Any], *, only_controllers: bool = False
) -> Iterator[str]:
    """`rows` are whole windows: every transaction there is for each time.

    `only_controllers` is about the run and not a window. A plan that reports only
    its groups has nothing else to count; a window of one that reports both can
    still hold a group by itself, whose requests are in the windows around it.
    """
    by_time: dict[datetime, list[Any]] = {}
    for row in rows:
        by_time.setdefault(row.time, []).append(row)
    who = {"application": run.application, "project": run.project, "run": run.run}

    for at, windows in sorted(by_time.items()):
        whole = new_sketch()
        count = errors = total = highest = 0
        lowest: int | None = None
        for row in windows:
            sketch, tags = from_bytes(row.sketch), row.tags or {}
            yield from _transaction(who, row.entity_id, sketch, tags, at)
            # A controller's row covers requests that have rows of their own.
            if only_controllers or not tags.get("controller"):
                whole.add(sketch)
                count += int(tags.get("count", 0))
                errors += int(tags.get("errorCount", 0))
                total += int(tags.get("total", 0))
                highest = max(highest, int(tags.get("max", 0)))
                low = int(tags.get("min", 0))
                lowest = low if lowest is None else min(lowest, low)
        merged = {"count": count, "errorCount": errors, "total": total, "max": highest}
        fields = _fields(whole, {**merged, "min": lowest or 0})
        if not count:
            # Still said, over whatever was sent before; but nothing took no time.
            fields = {"count": 0, "countError": 0}
        yield _line(
            MEASUREMENT,
            {**who, "transaction": OVERALL, "statut": "all"},
            {**fields, "hit": count},
            at,
        )


def _fields(sketch: Any, tags: dict[str, Any]) -> dict[str, Any]:
    count, slowest = int(tags.get("count", 0)), int(tags.get("max", 0))
    return {
        "count": count,
        "countError": int(tags.get("errorCount", 0)),
        "avg": int(tags.get("total", 0)) / count if count else 0,
        "min": int(tags.get("min", 0)),
        "max": slowest,
        **{f"pct{rank}": percentile(sketch, rank, slowest=slowest) for rank in PERCENTILES},
    }


def _transaction(
    who: dict[str, str], name: str, sketch: Any, tags: dict[str, Any], at: datetime
) -> Iterator[str]:
    fields = _fields(sketch, tags)
    # JMeter keeps "all" for the lot, and one named that would be counted into it.
    label = {**who, "transaction": f"{name} (transaction)" if name == OVERALL else name}
    yield _line(MEASUREMENT, {**label, "statut": "all"}, fields, at)
    good, bad = fields["count"] - fields["countError"], fields["countError"]
    yield _line(MEASUREMENT, {**label, "statut": "ok"}, {"count": good}, at)
    yield _line(MEASUREMENT, {**label, "statut": "ko"}, {"count": bad}, at)


def event_line(run: RunTags, title: str, text: str, at: datetime) -> str:
    """For an annotation, as JMeter marks the start and the end of a test."""
    who = {"application": run.application, "project": run.project, "run": run.run, "title": title}
    return _line(EVENTS, who, {"text": text}, at)


def _precise(url: str) -> str:
    parts = urlsplit(url)
    asked = [(key, value) for key, value in parse_qsl(parts.query) if key != "precision"]
    return urlunsplit(parts._replace(query=urlencode([*asked, ("precision", "ms")])))


async def send(url: str, token: str | None, lines: list[str], *, allow_private: bool) -> None:
    """The same line written twice is one point, so all of this can be repeated."""
    try:
        # Off the loop, which a slow name server would otherwise hold up.
        addresses = await asyncio.to_thread(
            resolved_targets,
            url,
            allow_private=allow_private,
            allow_http=allow_private,
            what="An address for results",
        )
    except WebhookRefused as exc:
        raise ExportFailed(str(exc)) from exc
    target = _precise(url)
    headers = {"host": urlsplit(url).netloc, "content-type": "text/plain; charset=utf-8"}
    if token:
        headers["authorization"] = f"Token {token}"
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        for start in range(0, len(lines), LINES_AT_ONCE):
            body = "\n".join(lines[start : start + LINES_AT_ONCE]).encode()
            try:
                answer = await client.post(
                    address_url(addresses[0], target),
                    content=body,
                    headers=headers,
                    extensions={"sni_hostname": urlsplit(url).hostname},
                )
            except httpx.HTTPError as exc:
                raise ExportFailed(f"It could not be reached ({type(exc).__name__}).") from exc
            if answer.status_code >= 300:
                # Its own words are not passed on: with the wrong address they are
                # the words of something that has nothing to do with this.
                raise ExportFailed(_meaning(answer.status_code))


def _meaning(status: int) -> str:
    if status in {401, 403}:
        return f"It refused the token (HTTP {status}). It needs one that may write there."
    if status == 404:
        return "It has no such organisation, bucket or database (HTTP 404)."
    if status in {400, 422}:
        return f"It did not accept the data (HTTP {status}). See its log."
    return f"It answered HTTP {status}."
