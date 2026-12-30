"""Entra ID, Okta and Google as their own documentation describes them.

Not one line of theirs, and no substitute for signing in with a real one: what is written
nowhere is not here. What is here is where they differ from the plain provider that the
stack runs (`images/idp-fixture`), and what each of them refuses.

- Entra ID: https://learn.microsoft.com/entra/identity-platform/id-token-claims-reference
- Okta: https://developer.okta.com/docs/api/openapi/okta-oauth/guides/overview
- Google: https://developers.google.com/identity/openid-connect/openid-connect

They answer for their own host names, so that what holds for Microsoft alone, say, is tried
with Microsoft's name.
"""

from __future__ import annotations

import base64
import hashlib
import time
import uuid
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from plimsoll_api.security import oidc

CLIENT_ID = "11111111-aaaa-4bbb-8ccc-222222222222"
SECRET = "a-client-secret"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OLD_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _jwk(key: rsa.RSAPrivateKey, kid: str, **also: str) -> dict[str, str]:
    numbers = key.public_key().public_numbers()
    return {
        "kty": "RSA",
        "use": "sig",
        "kid": kid,
        "n": _b64(numbers.n.to_bytes(256, "big")),
        "e": _b64(numbers.e.to_bytes(3, "big")),
        **also,
    }


class Provider:
    """What all three do. `person` is what the provider knows of who signs in."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str
    scopes: tuple[str, ...] = ("openid", "email", "profile")

    def __init__(self, **person: Any) -> None:
        self.person = person
        self.asked: list[str] = []
        self.sub = uuid.uuid4().hex
        self._codes: dict[str, dict[str, str]] = {}
        self._tokens: dict[str, set[str]] = {}
        self.userinfo_is_down = False

    def id_token(self, scopes: set[str]) -> dict[str, Any]:
        raise NotImplementedError

    def userinfo(self, scopes: set[str]) -> dict[str, Any]:
        raise NotImplementedError

    def keys(self) -> list[dict[str, str]]:
        return [_jwk(_OLD_KEY, "before", alg="RS256"), _jwk(_KEY, "now", alg="RS256")]

    def discovery(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": self.authorization_endpoint,
            "token_endpoint": self.token_endpoint,
            "userinfo_endpoint": self.userinfo_endpoint,
            "jwks_uri": self.jwks_uri,
            "scopes_supported": list(self.scopes),
            "response_types_supported": ["code"],
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def authorize(self, url: str) -> dict[str, str]:
        """What the browser brings back, after somebody has signed in there."""
        assert url.startswith(self.authorization_endpoint + "?"), url
        query = {name: value[0] for name, value in parse_qs(urlsplit(url).query).items()}
        assert query["client_id"] == CLIENT_ID and query["response_type"] == "code"
        # Each of them refuses the whole request for one word that it does not know.
        if set(query["scope"].split()) - set(self.scopes):
            return {"state": query["state"], "error": "invalid_scope"}
        code = uuid.uuid4().hex
        self._codes[code] = query
        return {"state": query["state"], "code": code}

    def _exchange(self, form: dict[str, str]) -> httpx.Response:
        began = self._codes.pop(form.get("code", ""), None)
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        if (
            began is None
            or form.get("grant_type") != "authorization_code"
            or (form.get("client_id"), form.get("client_secret")) != (CLIENT_ID, SECRET)
            or form.get("redirect_uri") != began["redirect_uri"]
            or _b64(digest) != began["code_challenge"]
        ):
            return httpx.Response(400, json={"error": "invalid_grant"})
        scopes = set(began["scope"].split())
        access = uuid.uuid4().hex
        self._tokens[access] = scopes
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": CLIENT_ID,
            "sub": self.sub,
            "iat": now,
            "exp": now + 3600,
            "nonce": began["nonce"],
            **self.id_token(scopes),
        }
        return httpx.Response(
            200,
            json={
                "token_type": "Bearer",
                "expires_in": 3599,
                "scope": began["scope"],
                "access_token": access,
                "id_token": jwt.encode(claims, _KEY, algorithm="RS256", headers={"kid": "now"}),
            },
        )

    def answer(self, request: httpx.Request) -> httpx.Response:
        url = f"https://{request.headers['host']}{request.url.path}"
        self.asked.append(url)
        if url == self.issuer.rstrip("/") + "/.well-known/openid-configuration":
            return httpx.Response(200, json=self.discovery())
        if url == self.jwks_uri:
            return httpx.Response(200, json={"keys": self.keys()})
        if url == self.token_endpoint and request.method == "POST":
            form = {name: value[0] for name, value in parse_qs(request.content.decode()).items()}
            return self._exchange(form)
        if url == self.userinfo_endpoint:
            if self.userinfo_is_down:
                return httpx.Response(503)
            scopes = self._tokens.get(request.headers.get("authorization", "")[7:])
            if scopes is None:
                return httpx.Response(401, json={"error": "invalid_token"})
            return httpx.Response(200, json={"sub": self.sub, **self.userinfo(scopes)})
        return httpx.Response(404)

    def installed(self, patch: pytest.MonkeyPatch) -> None:
        """Every host is this one, at a public address. Only for what `oidc` asks."""
        real = httpx.AsyncClient

        def client(**given: Any) -> httpx.AsyncClient:
            given["transport"] = httpx.MockTransport(self.answer)
            return real(**given)

        patch.setattr(
            oidc,
            "httpx",
            SimpleNamespace(AsyncClient=client, AsyncHTTPTransport=httpx.AsyncHTTPTransport),
        )

        def found(*_: Any, **__: Any) -> list[str]:
            return ["93.184.215.14"]

        patch.setattr(oidc, "resolved_targets", found)


class Entra(Provider):
    """`email` and `xms_edov` are there when the app registration asks for them, and groups
    are ids. More than 200 are left out, and the token says where to ask."""

    tenant = "72f988bf-86f1-41af-91ab-2d7cd011db47"
    host = "https://login.microsoftonline.com"
    issuer = f"{host}/{tenant}/v2.0"
    authorization_endpoint = f"{host}/{tenant}/oauth2/v2.0/authorize"
    token_endpoint = f"{host}/{tenant}/oauth2/v2.0/token"
    jwks_uri = f"{host}/{tenant}/discovery/v2.0/keys"
    userinfo_endpoint = "https://graph.microsoft.com/oidc/userinfo"
    scopes = ("openid", "profile", "email", "offline_access")

    def keys(self) -> list[dict[str, str]]:
        # No `alg`, and more in each than is needed.
        return [
            _jwk(key, kid, x5t=kid, issuer=self.issuer)
            for key, kid in ((_OLD_KEY, "before"), (_KEY, "now"))
        ]

    def id_token(self, scopes: set[str]) -> dict[str, Any]:
        said: dict[str, Any] = {
            "ver": "2.0",
            "tid": self.tenant,
            "oid": str(uuid.uuid4()),
            "nbf": int(time.time()),
            "uti": "x",
            "rh": "0.x.",
            "name": self.person["name"],
            # Looks like an address, and is a name to sign in with.
            "preferred_username": f"login-{self.person['email']}",
        }
        if self.person.get("optional_claims", True):
            said |= {"email": self.person["email"], "xms_edov": self.person.get("edov", True)}
        groups = self.person.get("groups")
        if groups is not None and len(groups) > 200:
            where = f"https://graph.microsoft.com/v1.0/users/{said['oid']}/getMemberObjects"
            said |= {
                "_claim_names": {"groups": "src1"},
                "_claim_sources": {"src1": {"endpoint": where}},
            }
        elif groups:
            said["groups"] = groups
        return said


class EntraV1(Entra):
    """The older issuer, which ends in a slash."""

    issuer = f"https://sts.windows.net/{Entra.tenant}/"


class Okta(Provider):
    """With an access token beside it, the ID token need not hold what was asked for: whether
    the address is verified is only at `/userinfo`. `thin` is one with nothing but the base."""

    issuer = "https://acme.okta.com"
    authorization_endpoint = f"{issuer}/oauth2/v1/authorize"
    token_endpoint = f"{issuer}/oauth2/v1/token"
    jwks_uri = f"{issuer}/oauth2/v1/keys"
    userinfo_endpoint = f"{issuer}/oauth2/v1/userinfo"
    scopes = ("openid", "email", "profile", "address", "phone", "offline_access", "groups")

    def id_token(self, scopes: set[str]) -> dict[str, Any]:
        base = {
            "ver": 1,
            "jti": "ID.x",
            "amr": ["pwd"],
            "idp": "00o1",
            "auth_time": 1,
            "at_hash": "x",
        }
        if self.person.get("thin"):
            return base
        said = base | {
            "name": self.person["name"],
            "email": self.person["email"],
            "preferred_username": self.person["email"],
        }
        if "groups" in scopes and "groups" in self.person:
            said["groups"] = self.person["groups"]
        return said

    def userinfo(self, scopes: set[str]) -> dict[str, Any]:
        said = {
            "name": self.person["name"],
            "preferred_username": self.person["email"],
            "email": self.person["email"],
            "email_verified": self.person.get("verified", True),
        }
        if "groups" in scopes and "groups" in self.person:
            said["groups"] = self.person["groups"]
        return said


class Google(Provider):
    """No groups, ever. `hd` is there for an account of an organisation, and only then does
    Google speak for the address, unless it is one of Gmail."""

    issuer = "https://accounts.google.com"
    authorization_endpoint = f"{issuer}/o/oauth2/v2/auth"
    token_endpoint = "https://oauth2.googleapis.com/token"
    jwks_uri = "https://www.googleapis.com/oauth2/v3/certs"
    userinfo_endpoint = "https://openidconnect.googleapis.com/v1/userinfo"

    def id_token(self, scopes: set[str]) -> dict[str, Any]:
        said = {"azp": CLIENT_ID, "at_hash": "x", **self.userinfo(scopes)}
        if self.person.get("short_issuer"):
            said["iss"] = "accounts.google.com"
        return said

    def userinfo(self, scopes: set[str]) -> dict[str, Any]:
        said = {
            "name": self.person["name"],
            "given_name": "x",
            "picture": "https://lh3.googleusercontent.com/a/x",
            "email": self.person["email"],
            "email_verified": self.person.get("verified", True),
        }
        if self.person.get("hd"):
            said["hd"] = self.person["hd"]
        return said
