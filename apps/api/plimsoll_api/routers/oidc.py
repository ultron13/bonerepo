"""Single sign-on: starting a flow, and finishing one.

Two endpoints, both unauthenticated by necessity -- signing in is what they
are for. What confines them is that neither takes anything from the caller that
decides who they become. The organisation comes from the slug in the path, the
identity comes from a signed token, and everything in between is looked up
from state this deployment wrote itself.

Neither holds a database connection while it waits for a provider. There are few of them,
for all organisations together, and a provider that has stopped answering would keep each
for as long as anybody is patient.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.messaging import get_bus
from plimsoll_api.observability import AUTH_FAILURES
from plimsoll_api.repositories import identity_providers as repo
from plimsoll_api.repositories import user_identities
from plimsoll_api.security import oidc
from plimsoll_api.security.oidc import OidcError
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.security.throttle import client_address, refuse_if_over_rate
from plimsoll_api.services import audit, own_groups, security_events
from plimsoll_api.services import oidc as service
from plimsoll_api.services.refresh import issue_family
from plimsoll_contracts.errors import ErrorCode

router = APIRouter(prefix="/api/v1/auth/oidc", tags=["auth"])

# Long enough for somebody to read a consent screen and find their phone;
# short enough that an abandoned flow is not a credential lying around.
FLOW_TTL_SECONDS = 600
FLOW_PREFIX = "oidc:flow:"
COOKIE_PATH = "/api/v1/auth/oidc"


def _cookie_of(state: str) -> str:
    """One for each flow, so that a second tab does not end the first one's."""
    return "plimsoll_sso_" + hashlib.sha256(state.encode()).hexdigest()[:16]


def _secure() -> bool:
    return get_settings().environment != "development"


def _redirect_uri() -> str:
    return get_settings().public_api_url.rstrip("/") + "/api/v1/auth/oidc/callback"


@router.get("/{slug}/start")
async def start(slug: str, request: Request) -> RedirectResponse:
    """Send somebody to their organisation's identity provider.

    The slug is the only thing the caller supplies, and all it can do is choose
    which provider they are sent to -- it cannot make them anybody. A slug that
    names no provider is refused the same way a wrong one is, so this is not a
    way to enumerate which organisations use single sign-on.

    Anybody may ask, and each time something is kept for ten minutes, so one address may
    only ask so often.
    """
    await refuse_if_over_rate("sso", client_address(request), get_settings().sso_starts_per_minute)
    async with session_for_org(None, NOTHING) as session:
        provider = await repo.lookup_by_slug(session, slug)
    if provider is None:
        raise PlimsollError(
            ErrorCode.NOT_FOUND, "No single sign-on is configured for that organisation."
        )

    try:
        discovery = await oidc.described(provider.issuer)
    except OidcError as exc:
        raise PlimsollError(ErrorCode.INTERNAL, str(exc)) from exc

    state, nonce, verifier = oidc.new_state(), oidc.new_nonce(), oidc.new_verifier()
    # Server-side, keyed by a value the browser only ever echoes back. Putting
    # the nonce and the verifier in a cookie would hand both to whoever can
    # read one.
    await get_bus().client.set(
        FLOW_PREFIX + state,
        json.dumps(
            {
                "organizationId": str(provider.organization_id),
                "providerId": str(provider.id),
                "nonce": nonce,
                "verifier": verifier,
            }
        ),
        ex=FLOW_TTL_SECONDS,
    )

    redirect = RedirectResponse(
        oidc.authorization_url(
            discovery,
            client_id=provider.client_id,
            redirect_uri=_redirect_uri(),
            state=state,
            nonce=nonce,
            verifier=verifier,
        ),
        status_code=302,
    )
    # The browser that began is the one that may finish: without this, a link to the end
    # of somebody else's flow signs whoever opens it in as them. Lax, because the provider
    # sends the browser back from another site. It holds the state, which the browser is
    # shown anyway, and neither the nonce nor the verifier.
    redirect.set_cookie(
        _cookie_of(state),
        state,
        httponly=True,
        samesite="lax",
        secure=_secure(),
        max_age=FLOW_TTL_SECONDS,
        path=COOKIE_PATH,
    )
    return redirect


async def _note_another(
    org_id: uuid.UUID, exc: service.AnotherPerson, issuer: str, address: str | None
) -> None:
    """For an administrator to decide. In a transaction of its own: the sign-in's is undone."""
    async with session_for_org(org_id, EVERYTHING) as session:
        await user_identities.note_other(session, exc.user_id, issuer, exc.subject)
        await audit.record_for_user(
            session,
            org_id=org_id,
            user_id=exc.user_id,
            action="auth.sso_another_person",
            entity_type="user",
            entity_id=exc.user_id,
            metadata={"issuer": issuer, "subject": exc.subject},
            address=address,
        )


async def _enter(
    org_id: uuid.UUID, asked: Any, identity: oidc.Identity, address: str
) -> tuple[str, uuid.UUID]:
    """The part that is written here, once the provider has said who it is. All of it, or
    nothing."""
    async with session_for_org(org_id, EVERYTHING) as session:
        # As it is now. What was asked, and with what, may have been changed meanwhile, and
        # who may come in follows from this one.
        provider = await repo.get_for_org(session)
        if (
            provider is None
            or not provider.enabled
            or (provider.issuer, provider.client_id) != (asked.issuer, asked.client_id)
        ):
            raise OidcError("Single sign-on was changed during this sign-in. Please start again.")
        # The role is read when the refresh cookie is traded for an access token, so
        # it is not carried through this response.
        signed_in = await service.sign_in(
            session, org_id=org_id, identity=identity, provider=provider
        )
        user_id = signed_in.user_id

        await audit.record_for_user(
            session,
            org_id=org_id,
            user_id=user_id,
            action="auth.sso_sign_in",
            entity_type="user",
            entity_id=user_id,
            metadata={"issuer": provider.issuer, "subject": identity.subject},
            address=address,
        )
        if signed_in.moved:
            await audit.record_for_user(
                session,
                org_id=org_id,
                user_id=user_id,
                action="user.address_changed",
                entity_type="user",
                entity_id=user_id,
                metadata={"before": signed_in.moved[0], "after": signed_in.moved[1]},
                address=address,
            )
        if signed_in.known_before:
            # By their address alone. Whoever reads this can still ask whether it was them.
            await audit.record_for_user(
                session,
                org_id=org_id,
                user_id=user_id,
                action="auth.sso_known_anew",
                entity_type="user",
                entity_id=user_id,
                metadata={"before": signed_in.known_before, "after": identity.subject},
                address=address,
            )
        if signed_in.changed:
            await audit.record_for_user(
                session,
                org_id=org_id,
                user_id=user_id,
                action="auth.sso_roles_changed",
                entity_type="user",
                entity_id=user_id,
                metadata=signed_in.changed,
                address=address,
            )
        if identity.groups is None:
            # Nothing was given or taken on it. Somebody has to know, because the provider
            # goes on leaving them out until it is told which to send.
            await audit.record_for_user(
                session,
                org_id=org_id,
                user_id=user_id,
                action="auth.sso_groups_left_out",
                entity_type="user",
                entity_id=user_id,
                address=address,
            )
        refresh = await issue_family(session, user_id, org_id, by_sign_on=True)
        return refresh, user_id


@router.get("/callback")
async def callback(
    request: Request,
    response: Response,
    state: str = Query(...),
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    """Finish the flow and issue this deployment's own tokens.

    The provider's answer is never trusted further than the ID token it is
    signed into. Nothing from the query string decides who the caller becomes.
    """
    settings = get_settings()
    if error:
        # The provider's own error text is not echoed onward: it reaches a
        # browser, and it can carry identifiers from the request.
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, "The identity provider refused the sign-in.")
    if not code:
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, "The identity provider returned no code.")

    # Asked before the flow is taken, so that nobody else's request can use it up.
    if not hmac.compare_digest(request.cookies.get(_cookie_of(state), "").encode(), state.encode()):
        AUTH_FAILURES.labels(reason="single_sign_on").inc()
        raise PlimsollError(
            ErrorCode.UNAUTHENTICATED,
            "This sign-in was not started in this browser, or it has expired. Please start again.",
        )

    # Consumed, not read: a state that can be replayed is a code that can be
    # replayed with it.
    raw = await get_bus().client.getdel(FLOW_PREFIX + state)
    if raw is None:
        raise PlimsollError(
            ErrorCode.UNAUTHENTICATED,
            "This sign-in has expired or was already completed. Please start again.",
        )
    flow: dict[str, Any] = json.loads(raw)
    org_id = uuid.UUID(flow["organizationId"])

    async with session_for_org(org_id, EVERYTHING) as session:
        provider = await repo.get_for_org(session)
        if provider is None or not provider.enabled:
            raise PlimsollError(
                ErrorCode.UNAUTHENTICATED, "Single sign-on is no longer configured."
            )
    secret = get_key_provider().decrypt(
        bytes(provider.client_secret_ciphertext), provider.client_secret_key_ref
    )

    try:
        discovery = await oidc.described(provider.issuer)
        tokens = await oidc.exchange_code(
            discovery,
            code=code,
            redirect_uri=_redirect_uri(),
            client_id=provider.client_id,
            client_secret=secret.decode(),
            verifier=flow["verifier"],
        )
        identity = await oidc.identify(
            discovery,
            tokens,
            client_id=provider.client_id,
            nonce=flow["nonce"],
            groups_claim=provider.groups_claim,
        )
        refresh, user_id = await _enter(org_id, provider, identity, client_address(request))
    except OidcError as exc:
        AUTH_FAILURES.labels(reason="single_sign_on").inc()
        security_events.later(security_events.sso_refused(org_id, client_address(request)))
        if isinstance(exc, service.AnotherPerson):
            await _note_another(org_id, exc, provider.issuer, client_address(request))
        raise PlimsollError(ErrorCode.UNAUTHENTICATED, str(exc)) from exc
    await own_groups.keep(org_id, user_id, identity.groups)

    # No token in the URL. The refresh cookie set below is what the browser
    # carries back, and the page it lands on trades that for an access token
    # over a request nobody else sees. A token in a fragment would survive in
    # browser history and in anything that logs a location, for the whole
    # fifteen minutes it stays valid.
    redirect = RedirectResponse(
        settings.public_web_url.rstrip("/") + "/sign-in/complete", status_code=302
    )
    redirect.set_cookie(
        "plimsoll_refresh",
        refresh,
        httponly=True,
        samesite="lax",
        secure=_secure(),
        max_age=settings.refresh_token_ttl_seconds,
        path="/api/v1/auth",
    )
    redirect.delete_cookie(_cookie_of(state), path=COOKIE_PATH)
    return redirect
