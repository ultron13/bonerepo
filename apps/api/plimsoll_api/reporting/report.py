"""A run on paper, for people who will never sign in.

One HTML page with nothing outside itself, and the same page as a PDF. The numbers are
the ones the run kept when it was judged, which are the ones the API and the page show:
nothing is worked out here.

Every word in it may be a stranger's: a transaction's name, an error's text. The template
escapes them all, and whatever sets the page may fetch nothing.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined
from sqlalchemy.ext.asyncio import AsyncSession
from weasyprint import HTML  # type: ignore[import-untyped]
from weasyprint.urls import URLFetcher  # type: ignore[import-untyped]

from plimsoll_api.config import get_settings
from plimsoll_api.errors import PlimsollError
from plimsoll_api.notifying.message import ended
from plimsoll_api.repositories import notifications as names_repo
from plimsoll_api.repositories import run_errors as errors_repo
from plimsoll_api.services import results
from plimsoll_api.services import runs as runs_service
from plimsoll_contracts import arrivals
from plimsoll_contracts.arrivals import ArrivalStage
from plimsoll_contracts.comparison import RunComparison
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.results import RunMetricsResponse

# What fits on a page and is read. The rest is on the run's page.
MOST_ERRORS = 10
OPERATORS = {"lt": "under", "lte": "at most", "gt": "over", "gte": "at least"}


@dataclass(frozen=True)
class Facts:
    filename: str
    shown: dict[str, Any]


def _filename(test: str, number: int) -> str:
    plain = re.sub(r"[^A-Za-z0-9]+", "-", test).strip("-").lower()[:60] or "test"
    return f"plimsoll-{plain}-run-{number}"


def _long(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    parts = [(hours, "h"), (minutes, "min"), (rest, "s")]
    return " ".join(f"{count} {unit}" for count, unit in parts if count) or "0 s"


def _actual(rule: dict[str, Any]) -> str:
    """In the unit the limit was written in, as the page does it."""
    value = rule.get("actual")
    if value is None:
        return "-"
    unit = (rule.get("unit") or "").strip()
    if unit in {"%", "percent"}:
        return f"{value:.2%}"
    if unit == "s":
        return f"{value / 1000:.2f} s"
    if unit == "rpm":
        return f"{value * 60:.0f} rpm"
    return f"{value:g} {unit}".strip()


async def gather(session: AsyncSession, run_id: uuid.UUID) -> Facts:
    run = await runs_service.require(session, run_id)
    named = await names_repo.run_with_names(session, run_id)
    if run.status not in {"COMPLETED", "FAILED"} or named is None:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, "There is a report once a run has ended.")
    summary, snapshot = run.summary or {}, run.configuration_snapshot
    kept, compared = summary.get(results.KEPT_RESULTS), summary.get(results.KEPT_COMPARISON)
    errors = await errors_repo.for_run(session, run_id)
    workload, plan = snapshot["workload"], snapshot["plans"][0]
    what, problem, said = ended(named)
    started = run.started_at.astimezone(UTC) if run.started_at else None
    return Facts(
        filename=_filename(named.test_name, run.run_number),
        shown={
            "test": named.test_name,
            "project": named.project_name,
            "number": run.run_number,
            "what": what,
            "problem": problem,
            "said": said,
            "degraded": run.degraded,
            "started": started.strftime("%-d %B %Y, %H:%M UTC") if started else "never",
            "started_iso": started.strftime("%Y-%m-%d %H:%M:%S") if started else "",
            "took": _long((run.ended_at - run.started_at).total_seconds()) if started else "-",
            "users": workload["virtualUsers"],
            "arrivals": arrivals.described(
                [ArrivalStage.model_validate(stage) for stage in workload["arrivals"]]
            )
            if workload.get("arrivals")
            else "",
            "duration": _long(workload["durationSeconds"]),
            "ramp": _long(workload["rampUpSeconds"]),
            "generators": len(snapshot.get("generators") or []),
            "plan": plan.get("planPath", ""),
            "commit": plan.get("commitSha", ""),
            "image": (snapshot.get("pool") or {}).get("image", ""),
            "targets": snapshot.get("targets") or [],
            "rules": [
                {
                    "name": rule["name"],
                    "verdict": rule["verdict"],
                    # A baseline's is a section of its own.
                    "whole_run": rule.get("wholeRun", False),
                    "detail": "" if rule["metric"] == "baseline" else rule.get("detail") or "",
                    "actual": _actual(rule),
                    "limit": f"{OPERATORS.get(rule['operator'], rule['operator'])} "
                    f"{rule['threshold']:g} {rule.get('unit') or ''}".strip(),
                }
                for rule in (summary.get("sla") or {}).get("rules") or []
            ],
            "results": RunMetricsResponse.model_validate(kept) if kept else None,
            "comparison": RunComparison.model_validate(compared) if compared else None,
            "errors": errors[:MOST_ERRORS],
            "more_errors": max(len(errors) - MOST_ERRORS, 0),
            "link": f"{get_settings().public_web_url.rstrip('/')}/runs/{run.id}",
            "made": datetime.now(UTC).strftime("%-d %B %Y, %H:%M UTC"),
            "version": get_settings().version,
        },
    )


_templates = Environment(
    loader=PackageLoader("plimsoll_api.reporting", "templates"),
    autoescape=True,
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def as_html(facts: Facts) -> str:
    return _templates.get_template("run.html").render(**facts.shown)


COLUMNS = (
    "Test", "Run", "Started", "Transaction", "Kind", "Requests", "Errors", "Errors (%)",
    "Average (ms)", "Lowest (ms)", "Median (ms)", "90th percentile (ms)",
    "95th percentile (ms)", "99th percentile (ms)", "Highest (ms)", "Per second",
    "Measured",
)  # fmt: skip
# Rows of both are in one table, so whoever adds them up has to choose.
WHOLE, STEADY = "whole run", "all users running"


def _cell(text: str) -> str:
    """A spreadsheet runs what starts like this. The names are a plan's, and whoever
    wrote the plan is not whoever opens the file."""
    return f"'{text}" if text.lstrip()[:1] in ("=", "+", "-", "@") or text[:1] in "\t\r" else text


def as_csv(facts: Facts) -> str:
    """One table, with the run on every row, so that several can be put together."""
    results: RunMetricsResponse | None = facts.shown["results"]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    rows = []
    if results is not None:
        for part, said in ((WHOLE, results), (STEADY, results.steady)):
            if said is None:
                continue
            if said.overall:
                rows.append(("Every request", "all", said.overall, part))
            rows += [
                (item.transaction, "group" if item.controller else "request", item, part)
                for item in said.transactions
            ]
    for name, kind, item, part in rows:
        writer.writerow(
            (
                _cell(facts.shown["test"]),
                facts.shown["number"],
                facts.shown["started_iso"],
                _cell(name),
                kind,
                item.count,
                item.error_count,
                round(item.error_rate * 100, 4),
                round(item.mean, 2),
                item.min,
                item.p50,
                item.p90,
                item.p95,
                item.p99,
                item.max,
                round(item.throughput, 3),
                part,
            )
        )
    # Excel takes a file for the local code page unless it begins with this.
    return "\ufeff" + out.getvalue()


class _Nothing(URLFetcher):  # type: ignore[misc]
    """There is nothing to fetch, and so nothing that a name in here could have
    fetched from inside this network."""

    def fetch(self, url: str, headers: Any = None) -> Any:
        raise ValueError("A report has everything in it already.")


def as_pdf(html: str) -> bytes:
    return bytes(HTML(string=html, url_fetcher=_Nothing()).write_pdf() or b"")
