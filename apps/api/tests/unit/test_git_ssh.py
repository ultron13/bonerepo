"""A repository over ssh, from a real server on this machine, that changes its key."""

from __future__ import annotations

import getpass
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from plimsoll_api.config import get_settings
from plimsoll_api.git import client
from plimsoll_api.git.client import GitAccess, GitError, fetch_plan, resolve_ref
from plimsoll_contracts.host_keys import fingerprint, read

SSHD = shutil.which("sshd", path=f"{os.environ.get('PATH', '')}:/usr/sbin")


def _run(*command: str, cwd: Path | None = None) -> str:
    return subprocess.run(command, check=True, capture_output=True, text=True, cwd=cwd).stdout  # noqa: S603


def _key(path: Path) -> str:
    path.unlink(missing_ok=True)
    _run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path))
    return " ".join(path.with_suffix(".pub").read_text().split()[:2])


@dataclass
class Server:
    root: Path
    port: int
    key: str = ""
    process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        assert SSHD
        self.stop()
        (self.root / "host").with_suffix(".pub").unlink(missing_ok=True)
        self.key = _key(self.root / "host")
        self.process = subprocess.Popen(  # noqa: S603
            [SSHD, "-D", "-e", "-f", str(self.root / "sshd_config")],
            stderr=(self.root / "log").open("ab"),
        )
        for _ in range(100):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.05)
        raise AssertionError((self.root / "log").read_text())

    def stop(self) -> None:
        if self.process is not None:
            self.process.terminate()
            self.process.wait(10)


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    if SSHD is None or shutil.which("ssh") is None:
        # Not quietly where it is meant to run.
        assert not os.environ.get("CI"), "this needs sshd"
        pytest.skip("needs sshd and ssh")
    if os.geteuid() == 0:
        Path("/run/sshd").mkdir(exist_ok=True)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    mine = _key(tmp_path / "mine")
    (tmp_path / "allowed").write_text(mine + "\n")
    (tmp_path / "sshd_config").write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {tmp_path}/host\nPidFile none\n"
        f"AuthorizedKeysFile {tmp_path}/allowed\nStrictModes no\nUsePAM no\n"
        "PasswordAuthentication no\nKbdInteractiveAuthentication no\n"
    )
    work = tmp_path / "work"
    (work / "perf").mkdir(parents=True)
    (work / "perf" / "plan.jmx").write_text("<jmeterTestPlan/>")
    _run("git", "init", "-qb", "main", cwd=work)
    for allowed in ("allowFilter", "allowAnySHA1InWant"):
        _run("git", "config", f"uploadpack.{allowed}", "true", cwd=work)
    _run("git", "add", ".", cwd=work)
    who = ("-c", "user.name=T", "-c", "user.email=t@example.com")
    _run("git", *who, "commit", "-qm", "plan", cwd=work)
    monkeypatch.setattr(get_settings(), "git_allowed_hosts", "localhost")
    found = Server(tmp_path, port)
    found.start()
    yield found
    found.stop()


def _access(server: Server, **more: object) -> GitAccess:
    access = GitAccess(
        url=f"ssh://{getpass.getuser()}@localhost:{server.port}{server.root}/work",
        kind="GIT_SSH_KEY",
        secret=(server.root / "mine").read_bytes(),
    )
    return replace(access, **more)  # type: ignore[arg-type]


async def test_a_host_is_remembered_and_then_held_to_it(server: Server) -> None:
    kept: list[str] = []

    async def remember(keys: list[str]) -> list[str]:
        kept.extend(keys)
        return keys

    found = await resolve_ref(_access(server, remember=remember), "main")
    assert kept == [server.key]

    known = _access(server, host_keys=tuple(kept))
    assert await resolve_ref(known, "main") == found
    async with fetch_plan(known, found.sha, "perf/plan.jmx") as root:
        assert (root / "perf/plan.jmx").is_file()

    # Another server at the same address, which is what somebody in between is.
    server.start()
    with pytest.raises(GitError, match="another SSH key"):
        await resolve_ref(known, "main")
    with pytest.raises(GitError, match="another SSH key"):
        async with fetch_plan(known, found.sha, "perf/plan.jmx"):
            pass
    assert kept == [known.host_keys[0]]


async def test_of_two_first_visits_the_later_is_held_to_the_first(server: Server) -> None:
    other = _key(server.root / "other")

    async def somebody_was_first(_: list[str]) -> list[str]:
        return [other]

    with pytest.raises(GitError, match="another SSH key"):
        await resolve_ref(_access(server, remember=somebody_was_first), "main")


async def test_a_connection_goes_to_the_address_that_was_checked(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """And is still held to the name: the address is where, and the name is who."""

    async def checked(_: str) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(client, "_check_destination", checked)
    # A name that leads nowhere, so that only the address can have been used.
    access = _access(server, host_keys=(server.key,))
    access = replace(access, url=access.url.replace("localhost", "git.invalid"))
    assert (await resolve_ref(access, "main")).sha


async def test_ssh_needs_a_key_for_ssh(server: Server) -> None:
    with pytest.raises(GitError, match="needs a Git SSH key"):
        await resolve_ref(replace(_access(server), kind=None, secret=None), "main")


def test_keys_are_read_however_people_have_them(tmp_path: Path) -> None:
    key = _key(tmp_path / "k")
    kind, blob = key.split()
    for text in (
        key,
        f"{key} root@git",
        f"git.example.com {key}",
        f"[git.example.com]:2222,192.0.2.1 {key} comment",
        f"# git.example.com:22 SSH-2.0-OpenSSH\n\n|1|c2FsdA==|aGFzaA== {key}\n{key}\n",
    ):
        assert read(text) == [key]
    for text in (f"@revoked * {key}", "git.example.com", f"{kind} {blob[:20]}", f"ssh-rsa {blob}"):
        with pytest.raises(ValueError, match=r"SSH key|begins with"):
            read(text)
    shown = _run("ssh-keygen", "-lf", str(tmp_path / "k.pub")).split()[1]
    assert fingerprint(key) == f"{kind} {shown}"
