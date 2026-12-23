"""A skill is believed, so one that names something long gone is a trap."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
SKILLS = sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md"))
# Where a skill may leave the front of a path off, because it said which part
# of the product it is about.
BASES = [
    ROOT,
    ROOT / "apps/api/plimsoll_api",
    ROOT / "apps/worker/plimsoll_worker",
    ROOT / "apps/agent/plimsoll_agent",
    ROOT / "packages/contracts/python",
    ROOT / "packages/contracts/python/plimsoll_contracts",
    ROOT / "packages/contracts/typescript/src",
    ROOT / "packages/cli",
    ROOT / "apps/api/tests/integration",
    ROOT / "apps/web",
]
# Belong to a run or to a user's own repository, not to this one.
ELSEWHERE = {"results.jtl", "plimsoll.yaml"}
PATH = re.compile(r"`([\w./-]+(?:\.(?:py|md|sh|ts|tsx|yaml|yml|jtl)|/))`")


def test_there_are_skills() -> None:
    assert SKILLS


@pytest.mark.parametrize("skill", SKILLS, ids=lambda path: path.parent.name)
def test_a_skill_can_be_found_and_what_it_names_exists(skill: Path) -> None:
    _, front, body = skill.read_text().split("---\n", 2)
    meta = yaml.safe_load(front)
    assert meta["name"] == skill.parent.name
    assert 40 < len(meta["description"]) <= 1024

    named = {path for path in PATH.findall(body) if path not in ELSEWHERE}
    missing = {
        path
        for path in named
        if "node_modules" not in path and not any((base / path).exists() for base in BASES)
    }
    assert not missing
