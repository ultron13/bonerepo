from __future__ import annotations

import base64
import binascii
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEVELOPMENT = "development"
MIN_JWT_SECRET_BYTES = 32
CREDENTIAL_KEY_BYTES = 32
# Published in this repository, and so known to everyone. A deployment that
# starts with one of these has no secret at all.
SECRETS = ("jwt_secret", "credential_key", "instance_token", "s3_secret_key", "azure_account_key")
PUBLISHED_VALUES = {
    "development-only-secret-change-me",
    "change-me-to-at-least-32-bytes-of-entropy",
    "ZGV2ZWxvcG1lbnQtb25seS1rZXktMzItYnl0ZXMhISE=",
    "development-only-instance-token",
    "plimsoll_dev_secret",
    # Microsoft's, for its emulator.
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==",
}


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _is_key(value: str) -> bool:
    try:
        return len(base64.urlsafe_b64decode(value)) == CREDENTIAL_KEY_BYTES
    except (binascii.Error, ValueError):
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PLIMSOLL_", extra="ignore")

    database_url: str
    # Migrations and the seed connect as the owner; the runtime never does. A
    # deployment gives this to the migration job alone: its role can switch
    # row-level security off, so a serving process has no business holding it.
    migration_database_url: str = ""
    redis_url: str
    jwt_secret: str
    # Encrypts the credentials table. No default: a built-in key is the same as
    # no encryption, discovered later.
    credential_key: str
    # Keys that no longer encrypt anything but still open rows written before
    # the last rotation. Comma-separated. A rotation adds the outgoing key
    # here, re-encrypts, and then removes it -- without this step the rotation
    # is a data loss rather than a rotation.
    credential_keys_retired: str = ""

    # Where this deployment is reachable from outside. Single sign-on needs
    # both: the redirect URI is registered at the identity provider and must
    # match to the character, and the browser has to be sent somewhere real
    # afterwards. Deriving them from the request would let a forwarded host
    # header choose where a sign-in lands.
    public_api_url: str = "http://localhost:8000"
    public_web_url: str = "http://localhost:3000"

    # The issuer is the trust anchor for single sign-on: over plain HTTP
    # anything on the path can rewrite the discovery document, and with it
    # every endpoint and the key set tokens are checked against. Off by
    # default, so a deployment that wants it has to say so. The development
    # compose says so, because its provider fixture is a container on a
    # private network with no certificate.
    oidc_allow_insecure_issuer: bool = False
    # Identity providers on private addresses, separated by commas: the issuer's host, and
    # any other host its discovery document names. By name and not for all, because the
    # issuer is an organisation's to choose and this deployment connects to it.
    oidc_allowed_hosts: str = ""

    # A webhook URL is supplied by a tenant and fetched by the control plane,
    # so by default it may only reach a public address -- otherwise it is a
    # way to read this deployment's own network, including the metadata
    # endpoint that hands out cloud credentials.
    #
    # Off by default and genuinely needed by some deployments: an on-premises
    # SIEM is often on the same private network. Turning it on means every
    # organisation on this instance can point a webhook at anything the
    # control plane can reach, so it belongs on a single-tenant install and
    # not on a shared one.
    webhook_allow_private_addresses: bool = False

    # The same for where results are sent, and plain http with it: an InfluxDB
    # beside this deployment rarely has a certificate. Off for the same reason.
    result_export_allow_private_addresses: bool = False

    # Docker only; on Kubernetes the chart's policy denies whatever a run's does not
    # allow. Off lets a run's generators connect anywhere, for a machine whose Docker
    # cannot apply the limits. Refused outside development.
    generator_network_limits: bool = True

    # What one generator may write before it is ended: its results, its log and whatever a
    # plan saves. In megabytes or gigabytes, as 500m or 10g.
    generator_disk_limit: str = Field(default="10g", pattern=r"^[1-9][0-9]{0,6}[mMgG]$")

    # The mail server that notifications go through. None, and email is refused.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "Plimsoll <plimsoll@localhost>"
    # starttls, ssl, or none for a relay on this machine's own network.
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    # Domains that may be written to, separated by commas. Empty is any: an
    # administrator of any organisation can then have this server mail anybody.
    notification_email_domains: str = ""

    # How long raw run artifacts are kept in object storage. This is the
    # largest thing this system produces -- a JTL from an hour-long test is
    # hundreds of megabytes per generator -- and it is set as a lifecycle rule
    # on the bucket rather than enforced by a job that would have to list
    # every object to find the old ones. Zero keeps them for ever, which some
    # deployments have to.
    artifact_retention_days: int = 90

    # Creates organisations, and nothing else. An operator's credential rather
    # than one this product issues: bringing a tenant into being cannot be
    # authorised from inside a tenant, because there is nobody in it yet.
    #
    # Empty means the route refuses outright. A default here would be a way
    # into every deployment that never set one, and the blast radius even when
    # set is bounded -- it can create an empty organisation and its first
    # administrator, and it cannot read anybody's data, because row-level
    # security does not care what created the row.
    instance_token: str = ""

    # Whose object storage. Everything about a run that is a file goes there.
    storage: Literal["s3", "azure", "gcs"] = "s3"
    # The bucket, or in Azure the container. The older name is still read.
    storage_bucket: str = ""

    # Empty is Amazon's own. Any other store that speaks S3 has an address.
    s3_endpoint: str = ""
    # Empty finds the identity of the pod or the machine. Except in development,
    # where these are the ones compose gives its store.
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "plimsoll-artifacts"
    s3_region: str = "us-east-1"
    # Where a presigned URL is signed for when it will be used from outside the
    # compose network -- a browser, or a test on the host. Empty means the
    # internal endpoint serves both, which is true of a real deployment.
    s3_public_endpoint: str = ""

    # https://<account>.blob.core.windows.net
    azure_account_url: str = ""
    # Empty finds the identity of the pod or the machine, which is the better way.
    azure_account_key: str = ""

    # Empty is Google's own.
    gcs_endpoint: str = ""

    # Origins the browser interface is served from. An explicit list, never a
    # wildcard: this API is reached with a bearer token, and a permissive
    # origin would let any page a user visits spend it.
    cors_origins: str = "http://localhost:3000"

    # Failed sign-ins only. The per-address limit does the real work; the
    # per-account one is generous because a stranger must not be able to aim it
    # at a colleague.
    auth_failure_limit: int = 8
    auth_failure_limit_per_address: int = 40
    auth_failure_window_seconds: int = 900
    # Single sign-ons begun from one address in a minute. A whole office can be behind one,
    # and each of them is a flow to keep.
    sso_starts_per_minute: int = 120
    # Whether X-Forwarded-For may be believed. Off unless a deployment says it
    # sits behind a proxy that sets it: trusting it by default lets anyone claim
    # a fresh address per attempt and walk through the throttle.
    trust_proxy_headers: bool = False

    # Every authenticated caller, and the one operation that starts traffic.
    requests_per_minute: int = 1200
    runs_per_minute: int = 30

    # Git hosts that may be plain http or resolve to a private address. An
    # in-house Git server goes here; every other repository must be public, or
    # "verify my repository" becomes a way to explore this network.
    git_allowed_hosts: str = ""

    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 1_209_600
    # A refresh token presented again within this many seconds of being replaced
    # is a second tab, not a thief.
    refresh_reuse_grace_seconds: int = 10
    # Production unless told otherwise: forgetting a variable must not be what
    # turns the safeguards off.
    environment: str = "production"
    log_level: str = "INFO"
    version: str = "0.1.17"
    git_sha: str = "unknown"

    @property
    def is_development(self) -> bool:
        return self.environment == DEVELOPMENT

    @property
    def bucket(self) -> str:
        return self.storage_bucket or self.s3_bucket

    @property
    def notification_email_domain_set(self) -> set[str]:
        return {domain.lower().lstrip("@") for domain in _split(self.notification_email_domains)}

    @property
    def git_allowed_host_set(self) -> set[str]:
        return {host.lower() for host in _split(self.git_allowed_hosts)}

    @property
    def oidc_allowed_host_set(self) -> set[str]:
        return {host.lower() for host in _split(self.oidc_allowed_hosts)}

    @model_validator(mode="after")
    def _store_is_named(self) -> Settings:
        if self.is_development and self.s3_endpoint and not self.s3_access_key:
            self.s3_access_key = "plimsoll"
            self.s3_secret_key = self.s3_secret_key or "plimsoll_dev_secret"
        if self.storage == "azure" and not self.azure_account_url:
            raise ValueError(
                "PLIMSOLL_STORAGE is azure, so set PLIMSOLL_AZURE_ACCOUNT_URL to "
                "https://<account>.blob.core.windows.net"
            )
        if bool(self.s3_access_key) != bool(self.s3_secret_key):
            raise ValueError(
                "Set both PLIMSOLL_S3_ACCESS_KEY and PLIMSOLL_S3_SECRET_KEY, or neither"
            )
        return self

    @model_validator(mode="after")
    def _safe_outside_development(self) -> Settings:
        """Refuse to start rather than start insecure."""
        if self.is_development:
            return self
        problems = []
        if len(self.jwt_secret.encode()) < MIN_JWT_SECRET_BYTES:
            problems.append(f"PLIMSOLL_JWT_SECRET must be at least {MIN_JWT_SECRET_BYTES} bytes")
        for name in SECRETS:
            if getattr(self, name) in PUBLISHED_VALUES:
                problems.append(
                    f"PLIMSOLL_{name.upper()} is a sample value published in the repository"
                )
        if not _is_key(self.credential_key):
            problems.append("PLIMSOLL_CREDENTIAL_KEY must be 32 bytes, base64url")
        if not all(_is_key(key) for key in _split(self.credential_keys_retired)):
            problems.append("PLIMSOLL_CREDENTIAL_KEYS_RETIRED must each be 32 bytes, base64url")
        if "*" in self.cors_origins:
            problems.append("PLIMSOLL_CORS_ORIGINS must list origins, never a wildcard")
        if not self.generator_network_limits:
            problems.append("PLIMSOLL_GENERATOR_NETWORK_LIMITS may be off only in development")
        if problems:
            raise ValueError("; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
