"""An alert on a number nobody counts is quiet for ever."""

import json
import re
from pathlib import Path

import yaml
from prometheus_client import generate_latest

from plimsoll_api import observability

ROOT = Path(__file__).resolve().parents[4]
RULES = ROOT / "infrastructure/kubernetes/plimsoll/files/alerts.yaml"
DASHBOARD = ROOT / "examples/grafana/plimsoll-health.json"
NAME = re.compile(r"plimsoll_[a-z_]+")


def _exposed() -> set[str]:
    assert observability.REQUESTS
    return set(NAME.findall(generate_latest().decode())) | {"plimsoll_http_request_seconds_bucket"}


def _alerts() -> list[dict[str, str]]:
    [group] = yaml.safe_load(RULES.read_text())["groups"]
    return list(group["rules"])


def test_every_number_they_read_is_one_we_count() -> None:
    read = {name for rule in _alerts() for name in NAME.findall(rule["expr"])}
    panels = json.loads(DASHBOARD.read_text())["panels"]
    read |= {n for p in panels for t in p["targets"] for n in NAME.findall(t["expr"])}
    assert read - _exposed() == set()


def test_what_an_alert_counts_is_there_before_it_happens() -> None:
    text = generate_latest().decode()
    for series in (
        'plimsoll_auth_failures_total{reason="replayed"} ',
        'plimsoll_runs_ended_total{outcome="incomplete"} ',
        "plimsoll_metric_messages_dropped_total ",
    ):
        assert series in text


def test_each_says_what_to_do() -> None:
    guide = (ROOT / "docs/operations.md").read_text()
    tested = (ROOT / "infrastructure/prometheus/alerts.test.yaml").read_text()
    for rule in _alerts():
        assert f"`{rule['alert']}`" in guide
        assert rule["alert"] in tested
