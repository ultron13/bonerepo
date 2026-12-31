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
  From Google it is not enough: it is true for a private account with the address
  of a company as well.

What a token leaves out, a provider may say at its `/userinfo`. Okta says there and
nowhere else whether an address is verified. It is asked with the access token of the
same sign-in, and only believed about the same person.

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
import logging
import secrets
import time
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
GOOGLE = "https://accounts.google.com"
# A provider's description of itself, its keys or a token. None is near this.
MOST_BYTES = 1024 * 1024


logger = logging.getLogger(__name__)


class OidcError(Exception):
    """The flow cannot continue. The message is safe to show a person."""


@dataclass(frozen=True)
class Discovery:
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    # As the provider writes it, and so as its tokens do. Some end in a slash.
    issuer: str
    userinfo_endpoint: str | None = None
    scopes: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Tokens:
    id_token: str
    # For `/userinfo`, and nothing else is ever asked with it.
    access_token: str | None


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
    method: str, url: str, form: dict[str, str] | None = None, *, bearer: str | None = None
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
                headers={"host": host} | ({"authorization": f"Bearer {bearer}"} if bearer else {}),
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


# By issuer: when it was read, and what it said. It names where to go, and no key.
_described: dict[str, tuple[float, Discovery]] = {}
DESCRIBED_SECONDS = 300


async def described(issuer: str) -> Discovery:
    """As the provider described itself in the last minutes. For the sign-ins, which are many
    and anybody may begin: a provider that is asked too often stops answering, and then nobody
    signs in. One that could not be read is asked again the next time."""
    read = _described.get(issuer)
    if read is not None and time.monotonic() - read[0] < DESCRIBED_SECONDS:
        return read[1]
    return await discover(issuer)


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
            userinfo_endpoint=document.get("userinfo_endpoint") or None,
            scopes=frozenset(document.get("scopes_supported") or ()),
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
    _described[issuer] = (time.monotonic(), found)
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
    # Only looked at: they answer nothing but a code, and a token.
    await _checked_address(discovery.token_endpoint)
    if discovery.userinfo_endpoint:
        await _checked_address(discovery.userinfo_endpoint)


def _scope(discovery: Discovery) -> str:
    """Okta sends groups only to whoever asks for them. Nobody else is asked: most providers
    refuse the whole sign-in for one word that they do not know."""
    okta = urlsplit(discovery.authorization_endpoint).path == "/oauth2/v1/authorize"
    wanted = "openid email profile"
    return f"{wanted} groups" if okta and "groups" in discovery.scopes else wanted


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
        "scope": _scope(discovery),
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
) -> Tokens:
    """Trade the authorisation code for an ID token, which is not looked at here."""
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
    access = body.get("access_token")
    return Tokens(str(token), access if isinstance(access, str) and access else None)


def _from_microsoft(issuer: str) -> bool:
    parts = urlsplit(issuer)
    return parts.scheme == "https" and parts.hostname in MICROSOFT


def _address_verified(claims: dict[str, Any], issuer: str) -> bool:
    """Whether somebody who may say so has said that the address is this person's.

    Entra ID says `xms_edov`: the domain of the address was proven by the tenant that the
    account is in. It is documented as a boolean and arrives as a word or a number as well.
    """
    if "email_verified" in claims or not _from_microsoft(issuer):
        return claims.get("email_verified") is True and not _private_google(claims, issuer)
    return str(claims.get("xms_edov")).lower() in {"true", "1"}


def _private_google(claims: dict[str, Any], issuer: str) -> bool:
    """An account that no organisation has made, with an address that is not Google's.

    Anybody can make one with the address they have at work, and still has it when they no
    longer work there. Google names the organisation in `hd`, and says that without it the
    address proves nothing.
    """
    return (
        issuer.rstrip("/") == GOOGLE
        and not claims.get("hd")
        and not str(claims.get("email")).lower().endswith("@gmail.com")
    )


def _elsewhere(claims: dict[str, Any], name: str) -> bool:
    named = claims.get("_claim_names")
    return (isinstance(named, dict) and name in named) or claims.get("hasgroups") is True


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
    return None if _elsewhere(claims, name) else []


async def _with_userinfo(
    claims: dict[str, Any], discovery: Discovery, access_token: str | None, groups_claim: str
) -> dict[str, Any]:
    """The claims, and what is missing among them from `/userinfo`. What the token says is
    signed, and stays."""
    no_groups = groups_claim not in claims and not _elsewhere(claims, groups_claim)
    if (
        not discovery.userinfo_endpoint
        or not access_token
        or not (no_groups or "email" not in claims or "email_verified" not in claims)
        # It has nothing there on whether an address is proven, nor on groups.
        or _from_microsoft(discovery.issuer)
    ):
        return claims
    try:
        status, said = await _ask("GET", discovery.userinfo_endpoint, bearer=access_token)
        if status != 200:
            raise OidcError(f"/userinfo answered {status}")
    except OidcError as exc:
        logger.warning("a provider's /userinfo could not be read: %s", exc)
        # Not known is not the same as none.
        return claims | {"hasgroups": True} if no_groups else claims
    if said.get("sub") != claims["sub"]:
        raise OidcError("The identity provider described somebody else.")
    wanted = {"name", "preferred_username", groups_claim}
    # An address and whether it is verified belong together.
    if str(claims.get("email", said.get("email"))).lower() == str(said.get("email")).lower():
        wanted |= {"email", "email_verified"}
    return {name: value for name, value in said.items() if name in wanted} | claims


async def identify(
    discovery: Discovery, tokens: Tokens, *, client_id: str, nonce: str, groups_claim: str
) -> Identity:
    """Who has signed in, by the token and whatever the provider adds to it."""
    claims = read(
        tokens.id_token,
        keys=await signing_keys(discovery),
        issuer=discovery.issuer,
        client_id=client_id,
        nonce=nonce,
    )
    claims = await _with_userinfo(claims, discovery, tokens.access_token, groups_claim)
    return person(claims, issuer=discovery.issuer, groups_claim=groups_claim)


def read(
    raw_token: str, *, keys: PyJWKSet, issuer: str, client_id: str, nonce: str
) -> dict[str, Any]:
    """What a token says, once it is sure that it is the provider's, for this deployment and
    for this sign-in. Without this nothing in it means anything."""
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
            # Google may write its own without the scheme, and says so.
            issuer=[issuer, "accounts.google.com"] if issuer == GOOGLE else issuer,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.InvalidTokenError as exc:
        raise OidcError(f"The identity token is not valid: {exc}") from exc

    if claims.get("nonce") != nonce:
        # The token is genuine and was not minted for this sign-in. Accepting
        # it would let one obtained anywhere else be replayed into this one.
        raise OidcError("The identity token does not belong to this sign-in.")
    return claims


def person(claims: dict[str, Any], *, issuer: str, groups_claim: str) -> Identity:
    """Whom claims that were read describe, if somebody vouches for their address."""
    # A provider may use 255 characters, and none that are not printed.
    if not str(claims["sub"]).isprintable() or not 0 < len(str(claims["sub"])) <= 512:
        raise OidcError("The identity provider's id for this person cannot be used.")
    help_with = ""
    if _from_microsoft(issuer) and "xms_edov" not in claims:
        help_with = (
            " At Microsoft Entra ID, add the optional claims email and xms_edov to the ID token."
        )
    email = claims.get("email")
    if not email:
        raise OidcError("The identity provider did not return an email address." + help_with)
    if claims.get("email_verified") is True and _private_google(claims, issuer):
        raise OidcError(
            "This is a private Google account, which anybody can make with this address. "
            "Sign in with the one that your organisation gave you in Google Workspace."
        )
    if not _address_verified(claims, issuer):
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
