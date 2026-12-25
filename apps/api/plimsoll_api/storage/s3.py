"""Amazon S3, and every store that speaks its protocol."""

from __future__ import annotations

import base64
import hashlib
import logging
from functools import cached_property
from pathlib import Path
from typing import Any

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from plimsoll_api.config import Settings
from plimsoll_api.storage.base import LONGEST_SECONDS, Upload, disposition, listed

logger = logging.getLogger(__name__)


def _add_content_md5(request: Any, **_: Any) -> None:
    """Some S3 implementations still require Content-MD5 on this request.

    botocore moved to CRC32 checksums and stopped sending MD5 except where it
    is mandatory; MinIO's PutBucketLifecycleConfiguration still asks for it and
    refuses the request without one. Harmless where it is not required, and
    the alternative was an expiry rule that is quietly never applied -- which
    is what happened, with the refusal going only to a log line.
    """
    body = request.body or b""
    if isinstance(body, str):
        body = body.encode()
    request.headers["Content-MD5"] = base64.b64encode(hashlib.md5(body).digest()).decode()  # noqa: S324


class S3Store:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._bucket = settings.bucket

    def _build(self, endpoint: str) -> Any:
        settings = self._settings
        client = boto3.client(
            "s3",
            # Left empty, boto3 finds Amazon's own for the region.
            endpoint_url=endpoint or None,
            # Left empty, boto3 finds the instance or pod identity instead.
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            region_name=settings.s3_region,
            # Path addressing: self-hosted stores rarely serve virtual-host buckets,
            # and a signature computed for the wrong style fails at use rather than
            # at signing, which is a miserable thing to debug.
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=60,
                retries={"max_attempts": 3},
            ),
        )
        client.meta.events.register(
            "before-sign.s3.PutBucketLifecycleConfiguration", _add_content_md5
        )
        return client

    @cached_property
    def client(self) -> Any:
        """For the control plane's own transfers, and for addresses used inside the
        cluster -- an agent reaches the store by its service name."""
        return self._build(self._settings.s3_endpoint)

    @cached_property
    def _public_client(self) -> Any:
        """For addresses that leave the cluster.

        SigV4 signs the Host header, so a URL cannot be rewritten after signing --
        it has to be signed for the host that will be used. A deployment where one
        name serves both leaves `s3_public_endpoint` empty and gets one client.
        """
        settings = self._settings
        return self._build(settings.s3_public_endpoint or settings.s3_endpoint)

    def check(self) -> None:
        """Creates it if it is missing: a store with no bucket is a deployment on
        its first morning."""
        try:
            self.client.head_bucket(Bucket=self._bucket)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in {"404", "NoSuchBucket"}:
                raise
            self.ensure()

    def ensure(self) -> None:
        try:
            self.client.head_bucket(Bucket=self._bucket)
        except ClientError:
            # Amazon wants the region said again, unless it is the one it began in.
            region = self._settings.s3_region
            where: dict[str, Any] = (
                {}
                if self._settings.s3_endpoint or region == "us-east-1"
                else {"CreateBucketConfiguration": {"LocationConstraint": region}}
            )
            # Racing another process to create it is fine; the loser sees it exists.
            try:
                self.client.create_bucket(Bucket=self._bucket, **where)
            except ClientError as exc:
                logger.warning("could not create the bucket %s: %s", self._bucket, exc)
        self._ensure_lifecycle()

    def _ensure_lifecycle(self) -> None:
        """Artifacts expire, or they accumulate for ever.

        This is the largest thing this system produces: a raw JTL from an
        hour-long test is hundreds of megabytes per generator, and nothing here
        ever deleted one. Half a gigabyte had collected on a development machine
        running nothing but the test suite.

        The rule is set on the bucket rather than enforced by a job, because the
        object store already knows how to do this and a job that has to list every
        object to find the old ones is a job that gets slower exactly as it
        becomes more necessary.

        A store that does not support lifecycle rules is not an error: expiry is
        then the operator's to arrange, and refusing to start over it would be
        worse than saying so.
        """
        days = self._settings.artifact_retention_days
        if days <= 0:
            # Deliberately kept for ever. Some deployments have to.
            return
        try:
            self.client.put_bucket_lifecycle_configuration(
                Bucket=self._bucket,
                LifecycleConfiguration={
                    "Rules": [
                        {
                            "ID": "plimsoll-artifacts",
                            "Status": "Enabled",
                            "Filter": {"Prefix": ""},
                            "Expiration": {"Days": days},
                            # An upload that failed part way leaves parts nothing
                            # will ever complete, and they are billed like storage
                            # because they are storage.
                            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
                        }
                    ]
                },
            )
        except ClientError as exc:
            logger.warning("could not set an expiry rule on %s: %s", self._bucket, exc)

    def clear_expired(self) -> int:
        return 0

    def presign_put(self, key: str, seconds: int) -> Upload:
        return Upload(
            self.client.generate_presigned_url(
                "put_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=min(seconds, LONGEST_SECONDS),
            )
        )

    def presign_get(self, key: str, seconds: int, download_as: str | None = None) -> str:
        parameters = {"Bucket": self._bucket, "Key": key}
        if download_as is not None:
            parameters["ResponseContentDisposition"] = disposition(download_as)
        client = self.client if download_as is None else self._public_client
        url: str = client.generate_presigned_url(
            "get_object", Params=parameters, ExpiresIn=min(seconds, LONGEST_SECONDS)
        )
        return url

    def put_bytes(self, key: str, payload: bytes) -> None:
        self.client.put_object(Bucket=self._bucket, Key=key, Body=payload)

    def get_bytes(self, key: str) -> bytes:
        body: bytes = self.client.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        return body

    def download_file(self, key: str, target: Path) -> None:
        self.client.download_file(self._bucket, key, str(target))

    def upload_file(self, source: Path, key: str) -> None:
        self.client.upload_file(str(source), self._bucket, key)

    def list_prefix(self, prefix: str) -> list[dict[str, Any]]:
        # Paged by the store at a thousand keys: a wide run has more than that.
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=prefix
        )
        return [
            listed(item["Key"], item["Size"], item["LastModified"])
            for page in pages
            for item in page.get("Contents", [])
        ]
