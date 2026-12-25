"""Through Apprise, which knows how Slack, Teams and mail servers like to be spoken to.

It knows a hundred others too, and would connect to whatever address it was given. So
an address is checked for its kind before it gets here (`ChannelInput`), and what
Apprise makes of it has to be that kind and no other.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import apprise
from apprise.plugins.email.base import NotifyEmail
from apprise.plugins.slack import NotifySlack
from apprise.plugins.workflows import NotifyWorkflows

from plimsoll_api.config import get_settings
from plimsoll_api.notifying.message import Message
from plimsoll_contracts.notifications import ChannelKind, recipients

KINDS = {
    ChannelKind.SLACK: (NotifySlack,),
    ChannelKind.TEAMS: (NotifyWorkflows,),
    ChannelKind.EMAIL: (NotifyEmail,),
}
NAMES = {ChannelKind.SLACK: "Slack", ChannelKind.TEAMS: "Teams"}
ANSWERED = re.compile(r"error=(\d{3})")


class NotSent(Exception):
    """In words for whoever set the channel up, and never with its address."""


def _asset() -> apprise.AppriseAsset:
    return apprise.AppriseAsset(
        app_id="Plimsoll",
        app_desc="Plimsoll",
        app_url="",
        secure_logging=True,
        # Nothing from this machine's own configuration.
        plugin_paths=[],
    )


def _mail(target: str) -> dict[str, Any]:
    settings = get_settings()
    if not settings.smtp_host:
        raise NotSent(
            "This installation has no mail server. Whoever runs it sets PLIMSOLL_SMTP_HOST."
        )
    domains = settings.notification_email_domain_set
    people = recipients(target)
    if outside := [
        who for who in people if domains and who.rsplit("@", 1)[1].lower() not in domains
    ]:
        raise NotSent(f"This installation does not send mail to {', '.join(outside)}.")
    return {
        "schema": "mailtos" if settings.smtp_security != "none" else "mailto",
        "host": settings.smtp_host,
        "smtp_host": settings.smtp_host,
        "port": settings.smtp_port,
        "user": settings.smtp_user or None,
        "password": settings.smtp_password or None,
        "from_addr": settings.smtp_from,
        "targets": people,
        "secure_mode": "insecure" if settings.smtp_security == "none" else settings.smtp_security,
    }


def service(kind: ChannelKind, target: str) -> Any:
    """What Apprise makes of it, if that is what was meant."""
    asked = _mail(target) if kind is ChannelKind.EMAIL else target.strip()
    made = apprise.Apprise.instantiate(asked, asset=_asset(), suppress_exceptions=True)
    if not isinstance(made, KINDS[kind]):
        raise NotSent(f"That is not an address {NAMES.get(kind, 'a mail server')} would give.")
    # Its own logo, fetched by whoever reads it from somebody else's server.
    for shown in ("include_image", "include_footer"):
        if hasattr(made, shown):
            setattr(made, shown, False)
    # The address was checked. One it is sent on to was not.
    setattr(made, "redirects", False)  # noqa: B010
    return made


def _send(kind: ChannelKind, target: str, message: Message) -> None:
    made = service(kind, target)
    with apprise.LogCapture(level=logging.WARNING) as said:  # type: ignore[no-untyped-call]
        arrived = made.notify(
            title=message.title,
            body=message.body,
            notify_type=apprise.NotifyType.WARNING
            if message.problem
            else apprise.NotifyType.SUCCESS,
            body_format=apprise.NotifyFormat.TEXT,
        )
        answer = ANSWERED.search(said.getvalue())
    if arrived:
        return
    if kind is ChannelKind.EMAIL:
        raise NotSent("The mail server did not take it, or could not be reached.")
    if answer is None:
        raise NotSent(f"{NAMES[kind]} could not be reached.")
    code = answer.group(1)
    gone = " Its address may have been withdrawn." if code in {"401", "403", "404", "410"} else ""
    raise NotSent(f"{NAMES[kind]} refused it (HTTP {code}).{gone}")


async def send(kind: ChannelKind, target: str, message: Message) -> None:
    """Off the loop: Apprise waits for the answer."""
    await asyncio.to_thread(_send, kind, target, message)
