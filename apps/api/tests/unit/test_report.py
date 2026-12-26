"""The page people without an account are sent."""

import csv
import io
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from plimsoll_api.reporting.report import Facts, as_csv, as_html, as_pdf
from plimsoll_contracts.results import RunMetricsResponse, SteadyPart, TransactionSummary

HOSTILE = '<img src="http://169.254.169.254/x"><script>alert(1)</script>'


def _summary(name: str, **changed: Any) -> TransactionSummary:
    given = {
        "count": 1200, "error_count": 12, "error_rate": 0.01, "min": 5, "max": 900, "mean": 120.0,
        "p50": 100, "p90": 200, "p95": 250, "p99": 400, "throughput": 20.0,
    }  # fmt: skip
    return TransactionSummary(transaction=name, **{**given, **changed})


def _facts(**changed: Any) -> Facts:
    shown: dict[str, Any] = {
        "test": "Checkout", "project": "Shop", "number": 7, "what": "broke a limit",
        "problem": True, "said": ["- Quick: 250 ms"], "degraded": False,
        "started": "1 December 2026, 12:00 UTC",
        "started_iso": "2026-12-01 12:00:00", "took": "5 min", "users": 50, "arrivals": "",
        "duration": "5 min",
        "ramp": "30 s", "generators": 2, "plan": "a.jmx", "commit": "abc123", "image": "gen:1",
        "targets": ["shop.test"], "errors": [], "more_errors": 0, "link": "https://p.test/runs/1",
        "made": "today", "version": "0", "comparison": None,
        "rules": [{"name": "Quick", "verdict": "FAIL", "detail": "", "actual": "250 ms",
                   "limit": "under 200 ms", "whole_run": False}],
        "results": RunMetricsResponse(
            run_id=uuid.uuid4(), total_samples=1200, total_errors=12,
            transactions=[_summary("Pay")], overall=_summary("All requests"),
        ),
    }  # fmt: skip
    return Facts(filename="x", shown={**shown, **changed})


def test_it_says_how_the_run_went_with_its_numbers() -> None:
    html = as_html(_facts())
    for part in (
        "This run broke a limit.",
        "under 200 ms",
        "1,200",
        "1.00%",
        "abc123",
        "shop.test",
    ):
        assert part in html


def test_nothing_in_it_comes_from_anywhere_else() -> None:
    html = as_html(_facts())
    assert "src=" not in html
    assert "<link" not in html
    assert "default-src 'none'" in html


def test_a_name_from_a_plan_is_only_ever_words() -> None:
    results = RunMetricsResponse(
        run_id=uuid.uuid4(), total_samples=1, total_errors=0, transactions=[_summary(HOSTILE)]
    )
    html = as_html(_facts(test=HOSTILE, project=HOSTILE, results=results))
    assert "<img" not in html
    assert "<script" not in html
    assert as_pdf(html).startswith(b"%PDF")


def test_the_pdf_fetches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even if the template one day let something through."""
    asked: list[str] = []

    def look_up(host: str, *_: Any, **__: Any) -> list[Any]:
        asked.append(host)
        return []

    monkeypatch.setattr("socket.getaddrinfo", look_up)
    assert as_pdf('<p>Hello<img src="http://inside.test/x">').startswith(b"%PDF")
    assert asked == []


def test_a_run_that_measured_nothing_still_has_a_report() -> None:
    html = as_html(_facts(results=None, rules=[], targets=[], what="could not run"))
    assert "could not run" in html
    assert "Results" not in html


def test_loading_the_api_prints_nothing() -> None:
    """`make contracts` reads what a program that imports it prints."""
    loaded = subprocess.run(
        [sys.executable, "-c", "import plimsoll_api.main"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert loaded.stdout == ""


def test_a_spreadsheet_gets_every_transaction_and_runs_none_of_them() -> None:
    names = ["Pay", '=HYPERLINK("http://x","y")', "+1", "-2", "@SUM(A1)", "  =1", 'a, "b"\nc']
    results = RunMetricsResponse(
        run_id=uuid.uuid4(),
        total_samples=1,
        total_errors=0,
        transactions=[_summary(name) for name in names],
        overall=_summary("x"),
    )
    text = as_csv(_facts(results=results, test="=Checkout"))
    # Excel needs this to know the encoding.
    assert text.startswith("\ufeff")
    first, *rest = csv.DictReader(io.StringIO(text.removeprefix("\ufeff")))
    assert first["Transaction"] == "Every request"
    assert (first["Requests"], first["Errors (%)"], first["95th percentile (ms)"]) == (
        "1200",
        "1.0",
        "250",
    )
    assert [row["Transaction"].lstrip("'") for row in rest] == names
    for row in [first, *rest]:
        assert not any(value.lstrip().startswith(("=", "+", "-", "@")) for value in row.values())


def test_a_run_that_measured_nothing_is_a_table_without_rows() -> None:
    assert len(as_csv(_facts(results=None)).splitlines()) == 1


def test_both_figures_are_in_the_page_and_in_the_table() -> None:
    results = RunMetricsResponse(
        run_id=uuid.uuid4(), total_samples=1200, total_errors=0,
        transactions=[_summary("Pay", p95=777), _summary("Sign in", p95=555)],
        overall=_summary("All requests", p95=666),
        steady=SteadyPart(
            began_at=datetime(2026, 12, 1, 12, 0, 35, tzinfo=UTC), left_out_seconds=32.4,
            transactions=[_summary("Pay", p95=333)], overall=_summary("All requests", p95=444),
        ),
    )  # fmt: skip
    rule = {"name": "In", "verdict": "PASS", "detail": "", "actual": "1", "limit": "2"}
    facts = _facts(results=results, rules=[{**rule, "whole_run": True}])
    html = as_html(facts)
    assert "From 12:00:35 UTC, leaving out the first 32 seconds" in html
    assert html.index("333") < html.index("The whole run") < html.index("777")
    assert "Over the whole run" in html

    rows = list(csv.DictReader(io.StringIO(as_csv(facts).removeprefix("\ufeff"))))
    assert [(r["Transaction"], r["95th percentile (ms)"], r["Measured"]) for r in rows] == [
        ("Every request", "666", "whole run"),
        ("Pay", "777", "whole run"),
        ("Sign in", "555", "whole run"),
        ("Every request", "444", "all users running"),
        ("Pay", "333", "all users running"),
    ]
