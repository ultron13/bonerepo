"""Talking to Git, with the secret kept off the command line.

`ps` on this container shows a git invocation with no credential in it: a token
reaches git through an askpass helper and the environment, an SSH key through a
0600 file named by GIT_SSH_COMMAND. Both live inside the per-operation
temporary directory, which is removed in a finally.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import shutil
import signal
import socket
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from plimsoll_api.config import get_settings

logger = logging.getLogger(__name__)

# For one operation -- a resolve, or a whole fetch -- not for each command in it.
TIMEOUT_SECONDS = 60
# No single file git writes may pass this, and a packfile is one file, so it
# bounds what a repository can put on the control plane's disk.
MAX_FILE_BYTES = 100 * 1_048_576
MAX_CONCURRENT_OPERATIONS = 4
DEFAULT_PORTS = {"http": 80, "https": 443, "ssh": 22}
COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")
# The username a token-only credential is presented under; the convention most
# Git hosts accept. Not a secret.
DEFAULT_TOKEN_USERNAME = "x-access-token"  # noqa: S105

ASKPASS = """#!/bin/sh
case "$1" in
  Username*) printf '%s' "$PLIMSOLL_GIT_USERNAME" ;;
  *) printf '%s' "$PLIMSOLL_GIT_PASSWORD" ;;
esac
"""


class GitError(Exception):
    """Git was unreachable, refused the credential, or did not know the ref."""


@dataclass(frozen=True)
class GitAccess:
    url: str
    kind: str | None = None
    secret: bytes | None = None


@dataclass(frozen=True)
class RefResolution:
    sha: str
    message: str | None = None
    committed_at: datetime | None = None


@dataclass(frozen=True)
class _Location:
    scheme: str
    host: str
    port: int


def _locate(url: str) -> _Location:
    if "://" not in url:
        # scp form: git@host:path
        authority, _, _ = url.partition(":")
        return _Location("ssh", authority.rpartition("@")[2].lower(), 22)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise GitError("The repository URL is malformed.") from exc
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        raise GitError("A repository URL must be http, https, or ssh.")
    return _Location(scheme, parts.hostname.lower(), port or DEFAULT_PORTS[scheme])


def repository_host(url: str) -> str:
    return _locate(url).host


async def _check_destination(url: str) -> list[str]:
    """Refuse a URL that points back into the network the API runs in.

    Without this, "verify my repository" is a way to make the control plane
    knock on internal doors and report what answered. Returns the git options
    that pin the connection to the address just checked, so a second DNS answer
    cannot send it somewhere else.
    """
    location = _locate(url)
    if location.host.startswith("-"):
        raise GitError("The repository URL is malformed.")
    if location.host in get_settings().git_allowed_host_set:
        return []
    if location.scheme == "http":
        raise GitError("The repository must be reached over https or ssh.")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(
            location.host, location.port, type=socket.SOCK_STREAM
        )
    except (OSError, UnicodeError) as exc:
        raise GitError("The Git host could not be found.") from exc
    addresses = sorted({str(entry[4][0]) for entry in found})
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise GitError(
            "The Git host resolves to a private address. An operator can permit it with "
            "PLIMSOLL_GIT_ALLOWED_HOSTS."
        )
    if location.scheme != "https":
        return []
    pinned = ",".join(f"[{a}]" if ":" in a else a for a in addresses)
    return ["-c", f"http.curloptResolve={location.host}:{location.port}:{pinned}"]


@asynccontextmanager
async def _workspace(access: GitAccess) -> AsyncIterator[tuple[dict[str, str], Path]]:
    workspace = Path(tempfile.mkdtemp(prefix="plimsoll-git-"))
    try:
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(workspace),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            # Never a local path, never ext::, whatever a stored row or a
            # redirect says.
            "GIT_ALLOW_PROTOCOL": "http:https:ssh",
        }
        if access.kind == "GIT_TOKEN" and access.secret is not None:
            secret = access.secret.decode()
            username, separator, password = secret.partition(":")
            if not separator:
                username, password = DEFAULT_TOKEN_USERNAME, secret
            askpass = workspace / "askpass.sh"
            askpass.write_text(ASKPASS)
            askpass.chmod(0o700)
            environment |= {
                "GIT_ASKPASS": str(askpass),
                "PLIMSOLL_GIT_USERNAME": username,
                "PLIMSOLL_GIT_PASSWORD": password,
            }
        elif access.kind == "GIT_SSH_KEY" and access.secret is not None:
            key = workspace / "id_key"
            material = access.secret
            key.write_bytes(material if material.endswith(b"\n") else material + b"\n")
            key.chmod(0o600)
            # Host keys are accepted on first use in v0.1: pinning needs a
            # known_hosts field the schema does not have, and HTTPS tokens are
            # the documented path.
            environment["GIT_SSH_COMMAND"] = (
                f"ssh -i {key} -o IdentitiesOnly=yes -o BatchMode=yes "
                "-o StrictHostKeyChecking=accept-new"
            )
        yield environment, workspace
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def _slots() -> asyncio.Semaphore:
    """One per event loop: cloning is heavy, and the API has other callers."""
    loop = asyncio.get_running_loop()
    slots: asyncio.Semaphore | None = getattr(loop, "_plimsoll_git_slots", None)
    if slots is None:
        slots = asyncio.Semaphore(MAX_CONCURRENT_OPERATIONS)
        loop._plimsoll_git_slots = slots  # type: ignore[attr-defined]
    return slots


# What git says, and what we say instead. The remote controls much of git's
# stderr, including the body of an error page, so none of it is passed on.
FAILURES = [
    (
        r"authentication failed|could not read username|permission denied|\b40[13]\b",
        "The Git host refused the credential.",
    ),
    (r"not found|\b404\b|does not appear to be a git", "No such repository, or no access to it."),
    (r"could not resolve host|name or service not known", "The Git host could not be found."),
    (r"redirect|\b30[1278]\b", "The Git host redirected elsewhere; use the final URL."),
    (
        r"reference is not a tree|unable to read tree|pathspec|not our ref|bad object",
        "The commit is not in the repository.",
    ),
    (r"file size limit|file too large", "The repository is too large to fetch."),
]


def _explain(stderr: str) -> str:
    lowered = stderr.lower()
    for pattern, message in FAILURES:
        if re.search(pattern, lowered):
            return message
    return "Git could not complete the operation."


async def _kill(process: asyncio.subprocess.Process) -> None:
    """The whole group: git's transport helpers outlive git itself."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await process.wait()


async def _run(
    arguments: list[str], *, environment: dict[str, str], cwd: Path | None = None
) -> str:
    limiter = shutil.which("prlimit")
    prefix = [limiter, f"--fsize={MAX_FILE_BYTES}", "--"] if limiter else []
    process = await asyncio.create_subprocess_exec(
        *prefix,
        "git",
        "-c",
        "http.followRedirects=false",
        "-c",
        "core.symlinks=false",
        *arguments,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
        cwd=str(cwd) if cwd else None,
        start_new_session=True,
    )
    try:
        stdout, stderr = await process.communicate()
    except asyncio.CancelledError:
        await _kill(process)
        raise

    if process.returncode != 0:
        text = stderr.decode(errors="replace").strip()
        logger.warning("git %s failed: %s", arguments[0], text[:2000])
        raise GitError(_explain(text))
    return stdout.decode(errors="replace")


@asynccontextmanager
async def _operation() -> AsyncIterator[None]:
    try:
        async with _slots(), asyncio.timeout(TIMEOUT_SECONDS):
            yield
    except TimeoutError as exc:
        raise GitError(f"Git did not finish within {TIMEOUT_SECONDS} seconds.") from exc


def _pick_ref(advertised: str, ref: str) -> str | None:
    """The commit a name means, by the exact names git would try.

    ls-remote matches on trailing path components, so asking for "main" also
    lists "someone/main". Taking the first line would let anyone who can push a
    branch decide what "main" pins.
    """
    found: dict[str, str] = {}
    for line in advertised.splitlines():
        sha, separator, name = line.strip().partition("\t")
        if separator and COMMIT_SHA.match(sha):
            found[name] = sha
    for name in (ref, f"refs/heads/{ref}", f"refs/tags/{ref}"):
        if name in found:
            # An annotated tag names a tag object; ^{} is the commit under it.
            return found.get(f"{name}^{{}}", found[name])
    return None


async def resolve_ref(access: GitAccess, ref: str) -> RefResolution:
    """A commit SHA resolves to itself.

    `ls-remote` advertises refs, not objects, so asking it about a commit would
    fail on the one input that is already immutable -- and pinning a commit is
    the whole point of pinning. Whether that commit exists in the repository is
    settled by the fetch that follows, which is where a wrong SHA is caught.
    """
    candidate = ref.strip()
    if COMMIT_SHA.match(candidate):
        return RefResolution(sha=candidate)

    if not candidate or candidate.startswith("-"):
        raise GitError(f"Ref {ref!r} is not a valid name.")
    async with _operation(), _workspace(access) as (environment, _):
        pin = await _check_destination(access.url)
        output = await _run(
            [
                *pin,
                "ls-remote",
                "--end-of-options",
                access.url,
                candidate,
                f"{candidate}^{{}}",
            ],
            environment=environment,
        )
    sha = _pick_ref(output, candidate)
    if sha is None:
        raise GitError(f"Ref {ref!r} did not resolve to a commit.")
    return RefResolution(sha=sha)


def _sparse_patterns(plan_path: str) -> list[str]:
    directory = PurePosixPath(plan_path).parent
    if directory == PurePosixPath("."):
        return ["/*"]
    escaped = re.sub(r"([\\*?\[\]])", r"\\\1", directory.as_posix())
    ancestors = PurePosixPath(escaped).parents
    return [f"/{escaped}/"] + [
        f"/{ancestor.as_posix()}/plimsoll.yaml".replace("/./", "/") for ancestor in ancestors
    ]


@asynccontextmanager
async def fetch_plan(access: GitAccess, sha: str, plan_path: str) -> AsyncIterator[Path]:
    """Blobless and sparse: history and unrelated blobs never cross the wire.

    The plan's own directory is checked out, which brings the data files beside
    it -- everything a plan references resolves by relative path from the plan
    file -- along with any manifest between there and the repository root.
    """
    if not COMMIT_SHA.match(sha):
        raise GitError("A plan is fetched at a commit, never at a name.")
    patterns = _sparse_patterns(plan_path)
    async with _workspace(access) as (environment, workspace):
        checkout = workspace / "checkout"
        async with _operation():
            pin = await _check_destination(access.url)
            await _run(
                [
                    *pin,
                    "clone",
                    "--quiet",
                    "--filter=blob:none",
                    "--no-checkout",
                    "--sparse",
                    "--end-of-options",
                    access.url,
                    str(checkout),
                ],
                environment=environment,
            )
            await _run(
                ["sparse-checkout", "set", "--no-cone", "--end-of-options", *patterns],
                environment=environment,
                cwd=checkout,
            )
            # The checkout fetches the blobs, so it needs the pin as well.
            await _run([*pin, "checkout", "--quiet", sha], environment=environment, cwd=checkout)
        yield checkout
