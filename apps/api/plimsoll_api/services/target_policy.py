"""The control that separates a load test from an attack.

An empty allowlist permits nothing. There is no implicit permit-all state and
no first-run convenience exception -- ADR-0007 rejected warn-and-audit, and a
policy that starts open is the same thing under another name.
"""

from __future__ import annotations

import ipaddress
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import target_policy as repo
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit
from plimsoll_contracts.elements import element_name
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.policy import TargetPolicyUpdate
from plimsoll_contracts.targets import (
    BLOCKED_NAMES,
    BLOCKED_NETWORKS,
    is_address,
    is_blocked,
    is_cidr,
    is_plain_hostname,
    matches_allowlist,
    never_in,
)

__all__ = ["current_policy", "matches_allowlist", "replace", "validate_entries"]


def _refuse(entry: str, reason: str) -> None:
    raise PlimsollError(
        ErrorCode.VALIDATION_FAILED,
        f"Allowlist entry {entry!r} is not permitted: {reason}",
        {"entry": entry},
    )


def validate_entries(entries: list[str]) -> None:
    for entry in entries:
        candidate = entry.strip().lower()
        if not candidate or candidate != entry.lower():
            _refuse(entry, "an entry must not be empty or padded with whitespace.")

        if is_cidr(candidate):
            network = ipaddress.ip_network(candidate, strict=False)
            if network.prefixlen < (8 if network.version == 4 else 16):
                _refuse(entry, "it permits too much of the address space to be a policy.")
            if any(network.overlaps(blocked) for blocked in BLOCKED_NETWORKS):
                _refuse(entry, "it overlaps loopback or link-local addresses.")
            # A range that only has one in it is an ordinary network, and that one stays closed.
            if any(
                ipaddress.ip_network(closed).prefixlen <= network.prefixlen
                for closed in never_in(candidate)
            ):
                _refuse(entry, "a cloud's own addresses are never reachable from a generator.")
            continue

        if "/" in candidate:
            _refuse(entry, "it looks like a URL or path; use a hostname, suffix, or CIDR.")

        bare = candidate.removeprefix(".")
        if candidate.startswith(".") and "." not in bare:
            _refuse(entry, "it permits an entire top-level domain.")
        if bare in BLOCKED_NAMES:
            _refuse(entry, "loopback and metadata hosts are never reachable from a generator.")
        if is_address(bare):
            if is_blocked(bare):
                _refuse(entry, "loopback, link-local and metadata addresses are never permitted.")
            continue
        if not is_plain_hostname(bare):
            _refuse(entry, "it is neither a hostname, a domain suffix, nor a CIDR.")


async def current_policy(session: AsyncSession) -> sa.Row[Any] | None:
    return await repo.current(session)


# What may be left out of a change, and then stays.
KEPT = ("allowed_elements", "max_virtual_users", "max_duration_seconds", "projects_need_targets")


def _said(row: Any | None) -> dict[str, Any]:
    return {
        "allowlist": list(row.allowlist) if row else [],
        "allowedElements": list(row.allowed_elements) if row else [],
        "maxVirtualUsers": row.max_virtual_users if row else None,
        "maxDurationSeconds": row.max_duration_seconds if row else None,
        "projectsNeedTargets": row.projects_need_targets if row else False,
    }


async def replace(
    session: AsyncSession, principal: AccessClaims, body: TargetPolicyUpdate
) -> sa.Row[Any]:
    validate_entries(body.allowlist)
    before = await repo.current(session)
    values = {name: getattr(body, name) for name in KEPT}
    if before is not None:
        # An older client that knows only of targets takes nothing else away.
        for name in KEPT:
            if name not in body.model_fields_set or (
                name == "allowed_elements" and values[name] is None
            ):
                values[name] = getattr(before, name)
    # A name JMeter knows by two is one here, and is compared as that.
    values["allowed_elements"] = sorted(
        {element_name(name) for name in values["allowed_elements"] or []}
    )
    row = await repo.insert_next_version(
        session,
        org_id=principal.organization_id,
        created_by=principal.user_id,
        allowlist=body.allowlist,
        **values,
    )
    was, now = _said(before), _said(row)
    await audit.record(
        session,
        principal=principal,
        action="target_policy.updated",
        entity_type="target_policy",
        entity_id=uuid.UUID(str(row.id)),
        metadata={
            "version": row.version,
            "entries": len(body.allowlist),
            **{name: {"before": was[name], "after": now[name]} for name in now},
        },
    )
    return row
