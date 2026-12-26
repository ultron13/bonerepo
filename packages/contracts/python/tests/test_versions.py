"""Versions that are written in two places, and are changed in one by Dependabot."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]


def test_the_browser_image_is_the_one_playwright_looks_for() -> None:
    lock = json.loads((ROOT / "apps/web/package-lock.json").read_text())
    wanted = lock["packages"]["node_modules/@playwright/test"]["version"]
    found = re.findall(r"playwright:v([\d.]+)-", (ROOT / "Makefile").read_text())
    assert found == [wanted]


@pytest.mark.parametrize("image", ["postgres", "chrislusf/seaweedfs"])
def test_the_chart_is_tried_with_what_docker_runs(image: str) -> None:
    files = ("docker/docker-compose.yml", "kubernetes/test/backing.yaml")
    tags = [
        re.findall(rf"image: {image}:(\S+)", (ROOT / "infrastructure" / name).read_text())
        for name in files
    ]
    assert tags[0] and tags[0] == tags[1]
