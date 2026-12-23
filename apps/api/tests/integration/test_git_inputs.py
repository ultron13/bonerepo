"""What is checked is what runs, whatever the repository looks like."""

import uuid

import pytest

from plimsoll_api.git import client as git
from plimsoll_api.git.client import GitAccess, GitError, fetch_plan, resolve_ref
from plimsoll_api.plans.jmx import parse_plan_file
from plimsoll_api.services import preflight, verify

pytestmark = pytest.mark.integration

PLANS = GitAccess("http://localhost:8081/public/plans.git")
ROOT = GitAccess("http://localhost:8081/public/root.git")


async def test_a_branch_that_only_ends_the_same_is_not_the_branch() -> None:
    """`aaa/main` matches `main` in ls-remote and sorts first. Taking the first
    line let anyone who could push a branch decide what `main` pinned."""
    main = await resolve_ref(PLANS, "main")
    decoy = await resolve_ref(PLANS, "aaa/main")
    assert main.sha != decoy.sha
    assert (await resolve_ref(PLANS, "refs/heads/main")).sha == main.sha


async def test_an_annotated_tag_is_the_commit_it_names() -> None:
    assert (await resolve_ref(PLANS, "v1")).sha == (await resolve_ref(PLANS, "main")).sha


@pytest.mark.parametrize("ref", ["*", "ma?n", "--upload-pack=touch /tmp/x", ""])
async def test_a_pattern_or_an_option_is_not_a_ref(ref: str) -> None:
    with pytest.raises(GitError):
        await resolve_ref(PLANS, ref)


async def test_a_plan_at_the_root_of_its_repository_is_found() -> None:
    sha = (await resolve_ref(ROOT, "main")).sha
    async with fetch_plan(ROOT, sha, "checkout.jmx") as root:
        assert parse_plan_file(root / "checkout.jmx", root).thread_groups == ["Shoppers"]
        assert (root / "data" / "users.csv").is_file()


async def test_a_manifest_above_the_plan_is_read() -> None:
    """It names another plan, so this one is not declared -- which used to pass
    in silence, because the manifest was never fetched."""
    report = await verify.run(ROOT, "nested/other.jmx", "main")
    assert "PLAN_NOT_DECLARED" in {finding.code for finding in report.findings}


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.2/r.git",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/r.git",
        "ssh://git@10.0.0.1/r.git",
        "file:///etc",
        "ext::sh -c whoami",
    ],
)
async def test_a_repository_cannot_be_somewhere_inside(url: str) -> None:
    with pytest.raises(GitError) as refused:
        await resolve_ref(GitAccess(url), "main")
    assert "whoami" not in str(refused.value)


async def test_a_slow_host_does_not_leave_processes_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import subprocess

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(git, "TIMEOUT_SECONDS", 1)
    with pytest.raises(GitError, match="did not finish"):
        await resolve_ref(GitAccess(f"http://localhost:{port}/slow.git"), "main")
    listing = await asyncio.to_thread(
        subprocess.run, ["ps", "-eo", "args"], capture_output=True, text=True, check=True
    )
    assert f":{port}/slow.git" not in listing.stdout
    server.close()


def _plan(access: GitAccess, ref: str, path: str) -> preflight.PlanInput:
    return preflight.PlanInput(
        script_repo_id=uuid.uuid4(),
        repo_name="same name",
        access=access,
        plan_path=path,
        ref=ref,
        virtual_users=1,
    )


async def test_two_plans_are_each_checked_at_their_own_commit() -> None:
    """Keyed by name, the second commit stood in for the first, and a plan was
    approved that nobody had read."""
    plans = [
        _plan(PLANS, "main", "perf/checkout.jmx"),
        _plan(ROOT, "main", "checkout.jmx"),
    ]
    assessment = await preflight.assess(
        preflight.PreflightInput(requested_users=2, plans=plans, free_capacity=10)
    )
    assert assessment.resolved[0] == (await resolve_ref(PLANS, "main")).sha
    assert assessment.resolved[1] == (await resolve_ref(ROOT, "main")).sha
    structure = next(c for c in assessment.report.checks if c.code == "TEST_STRUCTURE")
    assert structure.status == "FAIL", "a test runs one plan, and must not pretend otherwise"
