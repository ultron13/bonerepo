"""Saying on a commit how its run went.

A commit status and not a check run: only a registered GitHub App may make the second,
and every installation would need one of its own. See ADR-0013.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from plimsoll_api.config import get_settings
from plimsoll_api.git.client import COMMIT_SHA, GitError, repository_host
from plimsoll_api.notifying.message import ended
from plimsoll_api.security.webhooks import (
    NotResolved,
    WebhookRefused,
    address_url,
    resolved_targets,
)

TIMEOUT_SECONDS = 15
DESCRIPTION_LENGTH = 140
PART = re.compile(r"^(?!\.+$)[A-Za-z0-9._-]+$")
# Known to speak something else. Any other host is taken for a GitHub server of one's own.
OTHERS = frozenset({"gitlab.com", "bitbucket.org", "codeberg.org", "dev.azure.com"})


class NotTold(Exception):
    """Why a commit does not know. For the person who connected the repository, so it
    never holds the token or anything the server answered."""


@dataclass(frozen=True)
class Said:
    state: str
    description: str


def api_of(repo_url: str) -> str:
    """Where the repository is in GitHub's API, whichever way its address is written."""
    try:
        host = repository_host(repo_url)
        if "://" in repo_url:
            parts = urlsplit(repo_url)
            path, port, scheme = parts.path, parts.port, parts.scheme.lower()
        else:
            path, port, scheme = repo_url.partition(":")[2], None, "ssh"
    except (GitError, ValueError) as exc:
        raise NotTold("The repository's address is malformed.") from exc
    if host in OTHERS or host.endswith(".visualstudio.com"):
        raise NotTold(f"Results can be shown on commits in GitHub, and {host} is not GitHub.")
    names = path.strip("/").removesuffix(".git").split("/")
    if len(names) != 2 or not all(PART.match(name) for name in names):
        raise NotTold("A repository in GitHub has an address that ends in owner/name.")
    place = "/".join(names)
    if host == "github.com":
        return f"https://api.github.com/repos/{place}"
    if scheme == "http" and host not in get_settings().git_allowed_host_set:
        raise NotTold("The token would be sent over plain http. Use an https address.")
    # An ssh port is not where the API answers.
    where = f"{host}:{port}" if port and scheme != "ssh" else host
    return f"{'http' if scheme == 'http' else 'https'}://{where}/api/v3/repos/{place}"


def said_of(run: Any) -> Said:
    """No figure and no limit's name: everybody who can read the repository reads this,
    and that may be everybody."""
    if run.ended_at is None:
        return Said("pending", f"Run {run.run_number} goes on.")
    if run.status == "CANCELLED":
        return Said("error", f"Run {run.run_number} was cancelled.")
    what, _, _ = ended(run)
    state = {"passed": "success", "broke": "failure"}.get(what.replace(",", "").split()[0], "error")
    return Said(state, f"Run {run.run_number} {what}."[:DESCRIPTION_LENGTH])


async def tell(
    repo_url: str, secret: bytes, commit_sha: str, *, context: str, said: Said, link: str
) -> None:
    if not COMMIT_SHA.match(commit_sha):
        raise NotTold("The run has no commit to tell.")
    url = f"{api_of(repo_url)}/statuses/{commit_sha}"
    # Written "user:token" for Git, and only the second half is a token.
    token = secret.decode(errors="replace").strip().rpartition(":")[2]
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            status = await _post(
                url,
                token,
                {
                    "state": said.state,
                    "description": said.description,
                    "context": context,
                    "target_url": link,
                },
            )
    except (NotResolved, WebhookRefused) as exc:
        raise NotTold(str(exc)) from exc
    except (httpx.HTTPError, TimeoutError, UnicodeError) as exc:
        # The kind of failure and not its words, which may hold a header.
        raise NotTold(f"GitHub could not be reached ({type(exc).__name__}).") from exc
    if status == 201:
        return
    raise NotTold(
        {
            401: "GitHub does not know the token. It may have run out.",
            403: "The token may not write commit statuses in this repository.",
            404: "GitHub shows this token no such repository, or it may not write commit "
            "statuses there.",
            422: "GitHub does not know the commit, or has a thousand statuses for it.",
        }.get(status, f"GitHub answered {status}.")
    )


async def _post(url: str, token: str, body: dict[str, str]) -> int:
    parts = urlsplit(url)
    pinned = url
    if parts.hostname not in get_settings().git_allowed_host_set:
        # Connect to the address that was checked, under the name it is meant to have.
        found = await asyncio.to_thread(resolved_targets, url, what="The GitHub server")
        pinned = address_url(found[0], url)
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        answer = await client.post(
            pinned,
            json=body,
            headers={
                "host": parts.netloc,
                "authorization": f"Bearer {token}",
                "accept": "application/vnd.github+json",
                "x-github-api-version": "2022-11-28",
                "user-agent": "plimsoll",
            },
            extensions={"sni_hostname": parts.hostname},
        )
    return answer.status_code
