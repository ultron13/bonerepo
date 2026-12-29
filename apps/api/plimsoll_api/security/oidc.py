"""The OpenID Connect authorisation-code flow, and what has to be true of an
ID token before anybody is signed in on the strength of it.

Every check here exists because skipping it is a known way in:

* The signature, against the provider's published keys. Without it an ID token
  is a JSON document anybody can write.
* `iss`, against the issuer configured for this organisation. A valid token
  from a different provider is still somebody else's token.
* `aud`, against this deployment's client id. A token minted for another
  application at the same provider would otherwise be accepted here.
* `nonce`, against the value this deployment generated moments earlier. This
  is what stops a token obtained elsewhere being replayed into a sign-in.
* `exp` and `iat`, with a small tolerance for clock drift and no more.
* `email_verified`. An unverified address is a claim about an inbox nobody
  checked, and provisioning on one lets anybody who can register at the
  provider inherit an account by choosing an address. Microsoft Entra ID never
  sends it, and has a mark of its own that is taken for it from Microsoft alone.

PKCE is used even though this is a confidential client with a secret. It costs
one hash and removes the authorisation code from the set of things worth
stealing.

**Where it connects.** An administrator of an organisation names the issuer, and
the issuer's own document names the rest. All of them are asked by this
deployment, from inside its network, so each is held to what holds for a webhook:
https, a public address, and the connection goes to the address that was checked.
A provider on a private network is named by whoever runs the deployment, in
`PLIMSOLL_OIDC_ALLOWED_HOSTS`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from jwt import PyJWKSet

from plimsoll_api.config import get_settings
from plimsoll_api.security.webhooks import (
    NotResolved,
    WebhookRefused,
    address_url,
    resolved_targets,
)

# Long enough that guessing is not a strategy, and URL-safe.
STATE_BYTES = 32
NONCE_BYTES = 32
VERIFIER_BYTES = 48

CLOCK_SKEW_SECONDS = 60
DISCOVERY_TIMEOUT_SECONDS = 10

# Where Microsoft Entra ID issues tokens: everywhere, the United States' government, China.
MICROSOFT = frozenset(
    {
        "login.microsoftonline.com",
        "sts.windows.net",
        "login.microsoftonline.us",
        "login.partner.microsoftonline.cn",
        "sts.chinacloudapi.cn",
    }
)
# A provider's description of itself, its keys or a token. None is near this.
MOST_BYTES = 1024 * 1024


class OidcError(Exception):
    """The flow cannot continue. The message is safe to show a person."""


@dataclass(frozen=True)
class Discovery:
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    issuer: str


@dataclass(frozen=True)
class Identity:
    subject: str
    email: str
    name: str
    # None when the provider said that it left them out, which is not that there are none.
    groups: list[str] | None


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def new_state() -> str:
    return _b64(secrets.token_bytes(STATE_BYTES))


def new_nonce() -> str:
    return _b64(secrets.token_bytes(NONCE_BYTES))


def new_verifier() -> str:
    return _b64(secrets.token_bytes(VERIFIER_BYTES))


def challenge_for(verifier: str) -> str:
    return _b64(hashlib.sha256(verifier.encode()).digest())


def _host_of(url: str) -> str:
    """The host, of a URL that may be used."""
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError as exc:
        raise OidcError("The identity provider gave an address that is malformed.") from exc
    schemes = ("https", "http") if get_settings().oidc_allow_insecure_issuer else ("https",)
    if parts.scheme not in schemes or not host:
        raise OidcError("Every address of an identity provider must be https.")
    return host


async def _checked_address(url: str) -> str | None:
    """The address to connect to, or None for a host the operator vouched for."""
    host = _host_of(url)
    if host in get_settings().oidc_allowed_host_set:
        return None
    try:
        # Off the loop: a name server may take its time.
        return (await asyncio.to_thread(resolved_targets, url, allow_http=True))[0]
    except (NotResolved, UnicodeError) as exc:
        raise OidcError(f"The identity provider's host {host} could not be found.") from exc
    except WebhookRefused as exc:
        # Not which address: whoever starts a sign-in reads this, and is nobody yet.
        raise OidcError(
            f"The identity provider's host {host} is on a private network. Whoever runs "
            "this deployment can permit it with PLIMSOLL_OIDC_ALLOWED_HOSTS."
        ) from exc


async def _ask(
    method: str, url: str, form: dict[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    """What the provider answers. Redirects are not followed: where one leads was not
    checked."""
    address = await _checked_address(url)
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    # A proxy would look the name up again, for itself. A host the operator named may be
    # behind one.
    transport = httpx.AsyncHTTPTransport() if address else None
    try:
        async with (
            asyncio.timeout(DISCOVERY_TIMEOUT_SECONDS),
            httpx.AsyncClient(timeout=DISCOVERY_TIMEOUT_SECONDS, transport=transport) as http,
            http.stream(
                method,
                address_url(address, url) if address else url,
                data=form,
                headers={"host": host},
                extensions={"sni_hostname": parts.hostname},
            ) as response,
        ):
            body = b""
            async for part in response.aiter_bytes():
                body += part
                if len(body) > MOST_BYTES:
                    raise ValueError("too long")
            document = json.loads(body) if response.status_code == 200 else {}
            if not isinstance(document, dict):
                raise ValueError("not an object")
            return response.status_code, document
    except Exception as exc:
        raise OidcError(f"The identity provider at {host} could not be reached.") from exc


async def discover(issuer: str) -> Discovery:
    """Read the provider's own description of itself.

    Configuration names an issuer and nothing else, because every endpoint
    below it can move and a provider that publishes discovery is the only one
    that knows where they are now.
    """
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    status, document = await _ask("GET", url)
    if status != 200:
        raise OidcError(f"The identity provider at {issuer} could not be reached.")

    try:
        found = Discovery(
            authorization_endpoint=document["authorization_endpoint"],
            token_endpoint=document["token_endpoint"],
            jwks_uri=document["jwks_uri"],
            issuer=document["issuer"],
        )
    except KeyError as exc:
        raise OidcError(f"The provider's discovery document is missing {exc}.") from exc

    # A discovery document that names a different issuer than the one asked
    # for is either misconfigured or a redirect somewhere unintended, and
    # either way the trust anchor no longer matches what was configured.
    if found.issuer.rstrip("/") != issuer.rstrip("/"):
        raise OidcError(f"The provider at {issuer} identifies itself as {found.issuer}.")
    # A browser is sent there, and not this deployment, so only how is checked.
    _host_of(found.authorization_endpoint)
    return found


async def signing_keys(discovery: Discovery) -> PyJWKSet:
    status, document = await _ask("GET", discovery.jwks_uri)
    try:
        if status != 200:
            raise ValueError(status)
        return PyJWKSet.from_dict(document)
    except Exception as exc:
        raise OidcError("The identity provider's signing keys could not be read.") from exc


async def prove(issuer: str) -> None:
    """Everything a sign-in will need, tried by whoever configures it and not by the
    first person who signs in."""
    discovery = await discover(issuer)
    await signing_keys(discovery)
    # Only looked at: it answers nothing but a code.
    await _checked_address(discovery.token_endpoint)


def authorization_url(
    discovery: Discovery,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    nonce: str,
    verifier: str,
) -> str:
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge_for(verifier),
        "code_challenge_method": "S256",
    }
    separator = "&" if "?" in discovery.authorization_endpoint else "?"
    return f"{discovery.authorization_endpoint}{separator}{urlencode(query)}"


async def exchange_code(
    discovery: Discovery,
    *,
    code: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
    verifier: str,
) -> str:
    """Trade the authorisation code for an ID token. Returns the raw token."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
        "code_verifier": verifier,
    }
    status, body = await _ask("POST", discovery.token_endpoint, form)
    if status != 200:
        # The provider's own error text is not shown: it can carry the code and
        # the client id, and this message reaches a browser.
        raise OidcError("The identity provider rejected the sign-in.")

    token = body.get("id_token")
    if not token:
        raise OidcError("The identity provider returned no ID token.")
    return str(token)


def _from_microsoft(issuer: str) -> bool:
    parts = urlsplit(issuer)
    return parts.scheme == "https" and parts.hostname in MICROSOFT


def _address_verified(claims: dict[str, Any], issuer: str) -> bool:
    """Whether somebody who may say so has said that the address is this person's.

    Entra ID says `xms_edov`: the domain of the address was proven by the tenant that the
    account is in. It is documented as a boolean and arrives as a word or a number as well.
    """
    if "email_verified" in claims or not _from_microsoft(issuer):
        return claims.get("email_verified") is True
    return str(claims.get("xms_edov")).lower() in {"true", "1"}


def _groups(claims: dict[str, Any], name: str) -> list[str] | None:
    """The groups, or None when the token says that they are somewhere else.

    Entra ID leaves out a list that is too long, and says where to ask for it. Read as "in
    no groups", that would take a role from whoever is in the most of them.
    """
    found = claims.get(name)
    if isinstance(found, list):
        return [str(group) for group in found]
    if isinstance(found, str) and found:
        # Some send the only one as a word. Never split: a name may have a comma in it.
        return [found]
    elsewhere = claims.get("_claim_names")
    if (isinstance(elsewhere, dict) and name in elsewhere) or claims.get("hasgroups") is True:
        return None
    return []


def verify(
    raw_token: str,
    *,
    keys: PyJWKSet,
    issuer: str,
    client_id: str,
    nonce: str,
    groups_claim: str,
) -> Identity:
    """Everything in this module's docstring, in one place, before a person is
    signed in on the strength of this token."""
    try:
        wanted = jwt.get_unverified_header(raw_token)["kid"]
        key = next(
            key for key in keys.keys if key.key_id == wanted and key.public_key_use in ("sig", None)
        )
    except Exception as exc:
        raise OidcError("The identity provider's signing key could not be read.") from exc

    try:
        claims: dict[str, Any] = jwt.decode(
            raw_token,
            key.key,
            algorithms=["RS256", "RS384", "RS512", "ES256", "ES384"],
            audience=client_id,
            issuer=issuer,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.InvalidTokenError as exc:
        raise OidcError(f"The identity token is not valid: {exc}") from exc

    if claims.get("nonce") != nonce:
        # The token is genuine and was not minted for this sign-in. Accepting
        # it would let one obtained anywhere else be replayed into this one.
        raise OidcError("The identity token does not belong to this sign-in.")

    email = claims.get("email")
    if not email:
        raise OidcError("The identity provider did not return an email address.")
    if not _address_verified(claims, issuer):
        help_with = ""
        if _from_microsoft(issuer) and "xms_edov" not in claims:
            help_with = (
                " At Microsoft Entra ID, add the optional claims email and xms_edov to the "
                "ID token."
            )
        raise OidcError(
            "The identity provider has not verified this email address. "
            "An account is not created for an address nobody has confirmed." + help_with
        )

    return Identity(
        subject=str(claims["sub"]),
        email=str(email).lower(),
        name=str(claims.get("name") or claims.get("preferred_username") or email),
        groups=_groups(claims, groups_claim),
    )
