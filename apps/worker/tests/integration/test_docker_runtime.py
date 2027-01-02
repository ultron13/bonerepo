"""Containers, created and removed against the real daemon."""

import dataclasses
import shutil
import subprocess
import uuid

import pytest

from plimsoll_worker.runtime.base import Egress, GeneratorSpec
from plimsoll_worker.runtime.docker import DockerRuntime

pytestmark = pytest.mark.integration

IMAGE = "ghcr.io/ultron13/generator:dev"
# Resolved once, so the calls below name a full path rather than trusting PATH.
DOCKER = shutil.which("docker") or "docker"


def _spec(ordinal: int) -> GeneratorSpec:
    return GeneratorSpec(
        run_id=uuid.uuid4(),
        ordinal=ordinal,
        image=IMAGE,
        network="plimsoll_default",
        environment={"PLIMSOLL_SLEEP_FOREVER": "1"},
        labels={"plimsoll.test": "true"},
    )


async def test_a_generator_is_created_and_removed() -> None:
    runtime = DockerRuntime()
    handles = await runtime.provision([_spec(0)])
    try:
        assert len(handles) == 1
        assert handles[0].external_ref
        statuses = await runtime.status(handles)
        assert statuses[0].present is True
    finally:
        await runtime.teardown(handles)

    assert (await runtime.status(handles))[0].present is False


async def test_a_generator_never_restarts() -> None:
    """Invariant 6: a restarted generator resets virtual-user state mid-test
    and silently corrupts the run."""
    runtime = DockerRuntime()
    handles = await runtime.provision([_spec(0)])
    try:
        assert await runtime.restart_policy(handles[0]) in ("", "no")
    finally:
        await runtime.teardown(handles)


async def test_tearing_down_twice_is_not_an_error() -> None:
    runtime = DockerRuntime()
    handles = await runtime.provision([_spec(0)])
    await runtime.teardown(handles)
    await runtime.teardown(handles)


async def test_every_generator_gets_its_own_container() -> None:
    runtime = DockerRuntime()
    handles = await runtime.provision([_spec(0), _spec(1)])
    try:
        assert len({handle.external_ref for handle in handles}) == 2
    finally:
        await runtime.teardown(handles)


def _in_image(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [DOCKER, "run", "--rm", "--entrypoint", *command],
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_generator_image_carries_jmeter() -> None:
    """The version is pinned in the image, not resolved at run time: an
    air-gapped install is a stated goal, and a run must never depend on a
    download."""
    result = _in_image("/opt/jmeter/bin/jmeter", IMAGE, "--version")
    assert result.returncode == 0, result.stderr
    assert "5.6.3" in result.stdout + result.stderr


def test_the_generator_image_has_no_git() -> None:
    """Plans arrive as a staged bundle. A git binary here would invite the
    credential that staging exists to avoid."""
    result = _in_image("sh", IMAGE, "-c", "command -v git")
    assert result.returncode != 0, f"git is present at {result.stdout.strip()}"


async def test_a_generator_is_bounded() -> None:
    """A generator is the most likely thing here to exhaust a host.

    JMeter holds a heap sized for the load it is asked to produce, and an
    unbounded container that grows into the host takes the worker, the API and
    the database down with it -- the control plane killed by the thing it was
    controlling. A bounded one that runs out is capacity loss, which the run
    already knows how to report.
    """
    runtime = DockerRuntime()
    spec = GeneratorSpec(
        run_id=uuid.uuid4(),
        ordinal=0,
        image=IMAGE,
        network="plimsoll_default",
        environment={"PLIMSOLL_SLEEP_FOREVER": "1"},
        labels={"plimsoll.test": "true"},
        memory_limit="512m",
        cpu_limit=1.5,
    )
    handles = await runtime.provision([spec])
    try:
        limits = await runtime.limits_of(handles[0])
        assert limits["memory"] == 512 * 1024 * 1024
        assert limits["nano_cpus"] == 1_500_000_000
    finally:
        await runtime.teardown(handles)


async def test_a_generator_without_configured_limits_is_still_bounded() -> None:
    """No limit is not a safe default for this container.

    A pool that says nothing about resources gets the documented default rather
    than the host's entire memory.
    """
    runtime = DockerRuntime()
    handles = await runtime.provision([_spec(0)])
    try:
        assert (await runtime.limits_of(handles[0]))["memory"] > 0
    finally:
        await runtime.teardown(handles)


def _reaches(container: str, host: str, port: int) -> bool:
    connect = f"import socket; socket.create_connection(('{host}', {port}), timeout=5)"
    return (
        subprocess.run(  # noqa: S603
            [DOCKER, "exec", container, "python3.12", "-c", connect], capture_output=True
        ).returncode
        == 0
    )


def _may_change_its_network(container: str) -> bool:
    raw = "import socket; socket.socket(socket.AF_INET, socket.SOCK_RAW, 255)"
    asked = [DOCKER, "exec", "-u", "0", container, "python3.12", "-c", raw]
    return subprocess.run(asked, capture_output=True).returncode == 0  # noqa: S603


async def test_two_runs_reach_their_own_targets_and_nothing_else() -> None:
    """Both on one network, where before each could reach whatever the other could."""
    runtime = DockerRuntime()
    first, second = await runtime.provision([_spec(0)]), await runtime.provision([_spec(0)])
    try:
        assert _reaches(first[0].external_ref, "postgres", 5432)
        assert _reaches(first[0].external_ref, "objectstore", 9333)
        for handles, host in ((first, "demo-target"), (second, "script-fixture")):
            run_id = uuid.uuid4()
            egress = Egress(
                hosts=[host], networks=[], control=[("api", 8001), ("objectstore", 8333)]
            )
            await runtime.limit_egress(run_id, handles, egress)
            # Again, as every tick does.
            await runtime.limit_egress(run_id, handles, egress)

        shop, fixture = first[0].external_ref, second[0].external_ref
        assert _reaches(shop, "demo-target", 8080)
        assert not _reaches(shop, "script-fixture", 80)
        assert _reaches(fixture, "script-fixture", 80)
        assert not _reaches(fixture, "demo-target", 8080)
        for container in (shop, fixture):
            assert _reaches(container, "api", 8001)
            # Where people sign in.
            assert not _reaches(container, "api", 8000)
            assert _reaches(container, "objectstore", 8333)
            # The same machine, and what runs the store and not what it is for.
            assert not _reaches(container, "objectstore", 9333)
            for elsewhere in (("postgres", 5432), ("redis", 6379), ("169.254.169.254", 80)):
                assert not _reaches(container, *elsewhere)
            # What runs in there may not undo it, even as root.
            assert not _may_change_its_network(container)
        guards = runtime._guards_of(shop)
        assert len(guards) == 1
        # Another worker takes the run over. The guard knows what it let through, and stays.
        same = Egress(
            hosts=["demo-target"], networks=[], control=[("api", 8001), ("objectstore", 8333)]
        )
        await DockerRuntime().limit_egress(uuid.uuid4(), first, same)
        assert [guard.id for guard in runtime._guards_of(shop)] == [guards[0].id]
        # One that was asked for something else does not.
        other = dataclasses.replace(same, networks=["192.0.2.0/24"])
        await DockerRuntime().limit_egress(uuid.uuid4(), first, other)
        [replaced] = runtime._guards_of(shop)
        assert replaced.id != guards[0].id
    finally:
        await runtime.teardown([*first, *second])
    assert runtime._guards_of(first[0].external_ref) == []


async def test_one_that_writes_too_much_is_ended_alone() -> None:
    runtime = DockerRuntime()
    run_id = uuid.uuid4()
    specs = [
        dataclasses.replace(_spec(ordinal), run_id=run_id, disk_limit="20m") for ordinal in (0, 1)
    ]
    handles = await runtime.provision(specs)
    try:
        for handle, size in zip(handles, ("30M", "10M"), strict=True):
            container = runtime._client.containers.get(handle.external_ref)
            code, said = container.exec_run(["sh", "-c", f"head -c {size} /dev/zero > /tmp/x"])
            assert code == 0, said
        assert await runtime.over_disk(run_id) == [0]
        assert [state.present for state in await runtime.status(handles)] == [False, True]
        # It is gone, and nothing more is to be said of it.
        assert await runtime.over_disk(run_id) == []
    finally:
        await runtime.teardown(handles)
