"""What a principal may do, checked server-side on every route."""

from __future__ import annotations

from collections.abc import Callable

from plimsoll_api.dependencies import CurrentPrincipal
from plimsoll_api.errors import PlimsollError
from plimsoll_api.security.roles import (
    READ_PERMISSIONS,
    ROLE_PERMISSIONS,
    Permission,
    held_by,
    permissions_for,
)
from plimsoll_contracts.errors import ErrorCode

__all__ = [
    "READ_PERMISSIONS",
    "ROLE_PERMISSIONS",
    "Permission",
    "held_by",
    "permissions_for",
    "requires",
]


def requires(permission: Permission) -> Callable[..., None]:
    def guard(principal: CurrentPrincipal) -> None:
        if permission not in held_by(principal):
            raise PlimsollError(
                ErrorCode.PERMISSION_DENIED,
                f"This action requires the {permission} permission.",
            )

    return guard
