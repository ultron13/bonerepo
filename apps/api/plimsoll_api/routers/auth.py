from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Cookie, Request, Response

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.errors import PlimsollError
from plimsoll_api.observability import AUTH_FAILURES
from plimsoll_api.repositories import identity_providers
from plimsoll_api.repositories import users as user_repo
from plimsoll_api.security.throttle import (
    Throttled,
    client_address,
    record_failure,
    trying,
)
from plimsoll_api.security.tokens import issue_access_token
from plimsoll_api.services import audit, own_groups, passwords, security_events
from plimsoll_api.services.auth import (
    AuthenticationFailed,
    PasswordIsTemporary,
    ProviderDecides,
    WhichOrganisation,
    authenticate,
)
from plimsoll_api.services.refresh import (
    ConfirmAgain,
    RefreshRejected,
    issue_family,
    organization_for,
    revoke,
    rotate,
)
from plimsoll_contracts.auth import LoginRequest, MeResponse, PasswordChange, TokenResponse
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.groups import OwnGroups

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

REFRESH_COOKIE = "plimsoll_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=settings.environment != "development",
        max_age=settings.refresh_token_ttl_seconds,
        path=REFRESH_COOKIE_PATH,
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
) -> TokenResponse:
    address = client_address(request)
    try:
        # Before the password is checked, so a throttled request does not take as long as a
        # real one and become a way to learn which accounts exist. And before the database:
        # those who wait for their turn hold none of its connections.
        async with trying(body.email, address) as closed:
            try:
                async with session_for_org(None, NOTHING) as session:
                    access, refresh, ttl = await authenticate(
                        session,
                        body.email,
                        body.password,
                        address,
                        new_password=body.new_password,
                        organization=body.organization,
                        closed=closed,
                    )
            except AuthenticationFailed as exc:
                await record_failure(body.email, address, exc.tried)
                raise
    except Throttled:
        AUTH_FAILURES.labels(reason="throttled").inc()
        security_events.later(
            security_events.sign_in_throttled(body.email, address, body.organization)
        )
        raise
    except WhichOrganisation as exc:
        # Only the ones that this password opens.
        raise PlimsollError(
            ErrorCode.CONFLICT, str(exc), details={"organizations": exc.among}
        ) from exc
    except ProviderDecides as exc:
        AUTH_FAILURES.labels(reason="provider").inc()
        # Only whoever knows the password is told, so this says nothing of who uses what.
        raise PlimsollError(
            ErrorCode.PERMISSION_DENIED, str(exc), details={"signInWith": exc.slug}
        ) from exc
    except PasswordIsTemporary as exc:
        raise PlimsollError(
            ErrorCode.PASSWORD_CHANGE_REQUIRED,
            "This password was made for you. Choose your own to sign in.",
        ) from exc
    except AuthenticationFailed as exc:
        AUTH_FAILURES.labels(reason="password").inc()
        security_events.later(
            security_events.sign_in_refused(
                body.email, address, "auth.sign_in_refused", body.organization
            )
        )
        if exc.some_closed:
            raise Throttled from exc
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, str(exc)) from exc
    _set_refresh_cookie(response, refresh)
    return TokenResponse(access_token=access, expires_in=ttl)


@router.post("/password", response_model=TokenResponse)
async def change_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> TokenResponse:
    """Ends every session of theirs, and begins a new one for whoever changed it."""
    if principal.user_id is None:
        raise PlimsollError(ErrorCode.PERMISSION_DENIED, "An API key has no password.")
    profile = await user_repo.get_profile(session, principal.user_id)
    if profile is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "The account no longer exists.")
    address = client_address(request)
    # A page that somebody left open is not a place to try passwords at leisure.
    async with trying(profile.email, address, patience=0) as closed:
        if str(principal.user_id) in closed:
            raise Throttled
        try:
            await passwords.choose(
                session, principal.user_id, current=body.current_password, new=body.new_password
            )
        except passwords.PasswordNotRight as exc:
            await record_failure(profile.email, address, [principal.user_id])
            # Not a 401, which says that the session is over.
            raise PlimsollError(
                ErrorCode.VALIDATION_FAILED, "The current password is not right."
            ) from exc
    await audit.record(
        session,
        principal=principal,
        action="auth.password_changed",
        entity_type="user",
        entity_id=principal.user_id,
    )
    _set_refresh_cookie(
        response, await issue_family(session, principal.user_id, principal.organization_id)
    )
    return TokenResponse(
        access_token=issue_access_token(
            principal.user_id, principal.organization_id, profile.org_role
        ),
        expires_in=get_settings().access_token_ttl_seconds,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_tokens(
    request: Request,
    response: Response,
    plimsoll_refresh: str | None = Cookie(default=None),
) -> TokenResponse:
    if plimsoll_refresh is None:
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, "No refresh token was presented.")

    # The token is opaque, so the organisation is resolved first through the
    # pre-authentication lookup. Everything after runs inside that scope.
    async with session_for_org(None, NOTHING) as session:
        org_id = await organization_for(session, plimsoll_refresh)
    if org_id is None:
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, "The refresh token is not recognised.")

    # Carried out of the transaction rather than raised inside it: a replayed
    # token revokes its family, and raising here would roll that back.
    rejected: RefreshRejected | None = None
    profile = None
    async with session_for_org(org_id, EVERYTHING) as session:
        try:
            new_token, user_id, rotated_org, until = await rotate(session, plimsoll_refresh)
        except RefreshRejected as exc:
            rejected = exc
            if exc.replayed:
                AUTH_FAILURES.labels(reason="replayed").inc()
                logger.warning("a used session token was presented again; the session is ended")
                # In this transaction, which is committed for the same reason: the
                # session it ends and the record of why belong together.
                await audit.record_unattributed(
                    session,
                    org_id=org_id,
                    action="auth.session_replayed",
                    entity_type="user",
                    entity_id=exc.user_id,
                    address=client_address(request),
                )
        else:
            profile = await user_repo.get_profile(session, user_id)
    if isinstance(rejected, ConfirmAgain):
        # Only whoever holds the session is told, so this says nothing of who uses what.
        raise PlimsollError(
            ErrorCode.UNAUTHENTICATED, str(rejected), details={"signInAgain": rejected.slug}
        ) from rejected
    if rejected is not None:
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, str(rejected)) from rejected

    if profile is None:
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, "The account no longer exists.")
    if profile.status != "ACTIVE":
        # Deactivation revokes this user's token families, so a rotation should
        # already have been refused. This is the second lock: a family created
        # in the same moment as the deactivation would otherwise survive it,
        # and a refresh token lives fourteen days.
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, "This account is not active.")

    if new_token is not None:
        _set_refresh_cookie(response, new_token)
    settings = get_settings()
    return TokenResponse(
        access_token=issue_access_token(user_id, rotated_org, profile.org_role, until=until),
        expires_in=settings.access_token_ttl_seconds
        if until is None
        else min(
            settings.access_token_ttl_seconds, int((until - datetime.now(UTC)).total_seconds())
        ),
    )


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, plimsoll_refresh: str | None = Cookie(default=None)
) -> None:
    """Ends the session on the server, not only in this browser: a copied cookie
    has to stop working too. Repeating it is a no-op."""
    if plimsoll_refresh is not None:
        async with session_for_org(None, NOTHING) as session:
            org_id = await organization_for(session, plimsoll_refresh)
        if org_id is not None:
            async with session_for_org(org_id, EVERYTHING) as session:
                user_id = await revoke(session, plimsoll_refresh)
                if user_id is not None:
                    await audit.record_for_user(
                        session,
                        org_id=org_id,
                        user_id=user_id,
                        action="auth.signed_out",
                        entity_type="user",
                        entity_id=user_id,
                        address=client_address(request),
                    )
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)


@router.get("/me", response_model=MeResponse)
async def me(principal: CurrentPrincipal, session: TenantSession) -> MeResponse:
    if principal.user_id is None:
        # An API key is not somebody. Inventing a profile for one would put a
        # person's name on a pipeline's actions.
        raise PlimsollError(
            ErrorCode.PERMISSION_DENIED, "This endpoint describes a user, not an API key."
        )
    profile = await user_repo.get_profile(session, principal.user_id)
    if profile is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "The account no longer exists.")
    held = await user_repo.credentials(session, principal.user_id)
    return MeResponse(
        id=str(profile.id),
        email=profile.email,
        name=profile.name,
        org_role=profile.org_role,
        organization_id=str(profile.organization_id),
        signs_in_with="PROVIDER" if held is None or held.provider_only else "PASSWORD",
    )


@router.get("/me/groups", response_model=OwnGroups)
async def my_groups(principal: CurrentPrincipal, session: TenantSession) -> OwnGroups:
    """How the provider writes the groups of whoever asks, and of nobody else."""
    if principal.user_id is None:
        raise PlimsollError(
            ErrorCode.PERMISSION_DENIED, "This endpoint describes a user, not an API key."
        )
    provider = await identity_providers.get_for_org(session)
    groups, left_out = await own_groups.of(principal.organization_id, principal.user_id)
    return OwnGroups(
        single_sign_on=provider is not None and provider.enabled, groups=groups, left_out=left_out
    )
