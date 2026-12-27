"""Cloudflare R2 (S3-compatible) presigned URL and object storage service."""

from __future__ import annotations

import os
import re
from typing import Any, Literal

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

BucketKind = Literal["public", "private"]

DEFAULT_PUBLIC_BUCKET = "parame-public"
DEFAULT_PRIVATE_BUCKET = "parame-private"
PUBLIC_IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"

_WHITESPACE_RE = re.compile(r"\s")


def _validate_segment(value: str, label: str, *, allow_internal_slash: bool) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    if value.startswith("/") or value.endswith("/"):
        raise ValueError(f"{label} must not start or end with '/'")
    if _WHITESPACE_RE.search(value):
        raise ValueError(f"{label} must not contain whitespace")
    if "\\" in value or "\x00" in value:
        raise ValueError(f"{label} contains forbidden characters")
    if ".." in value:
        raise ValueError(f"{label} must not contain '..'")
    if "//" in value:
        raise ValueError(f"{label} must not contain empty path segments")
    if not allow_internal_slash and "/" in value:
        raise ValueError(f"{label} must not contain '/'")
    return value


def sanitize_key(prefix: str, handle: str, filename: str) -> str:
    """Build a safe R2 object key from prefix, handle, and filename.

    Rejects traversal sequences ('..'), leading/trailing slashes, backslashes,
    null bytes, empty components, and any whitespace.
    """
    clean_prefix = _validate_segment(prefix, "prefix", allow_internal_slash=True)
    clean_handle = _validate_segment(handle, "handle", allow_internal_slash=False).lower()
    clean_filename = _validate_segment(filename, "filename", allow_internal_slash=False)
    return f"{clean_prefix}/{clean_handle}/{clean_filename}"


def _validate_key(key: str) -> str:
    return _validate_segment(key, "key", allow_internal_slash=True)


class R2Storage:
    """Thin S3-compatible wrapper around Cloudflare R2 public/private buckets."""

    def __init__(
        self,
        *,
        public_bucket: str | None = None,
        private_bucket: str | None = None,
        endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        public_domain: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.public_bucket = (
            public_bucket
            if public_bucket is not None
            else os.environ.get("R2_PUBLIC_BUCKET", DEFAULT_PUBLIC_BUCKET)
        )
        self.private_bucket = (
            private_bucket
            if private_bucket is not None
            else os.environ.get("R2_PRIVATE_BUCKET", DEFAULT_PRIVATE_BUCKET)
        )
        self.endpoint_url = (
            endpoint_url
            if endpoint_url is not None
            else os.environ.get("R2_ENDPOINT")
        )
        self.access_key_id = (
            access_key_id
            if access_key_id is not None
            else os.environ.get("R2_ACCESS_KEY_ID")
        )
        self.secret_access_key = (
            secret_access_key
            if secret_access_key is not None
            else os.environ.get("R2_SECRET_ACCESS_KEY")
        )
        self.public_domain = (
            public_domain
            if public_domain is not None
            else os.environ.get("R2_PUBLIC_DOMAIN")
        )
        self._client = client

    def _resolve_bucket(self, bucket: BucketKind) -> str:
        if bucket == "public":
            return self.public_bucket
        if bucket == "private":
            return self.private_bucket
        raise ValueError(f"Unsupported bucket kind: {bucket!r}")

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not (self.endpoint_url and self.access_key_id and self.secret_access_key):
            raise RuntimeError(
                "R2 storage is not configured: R2_ENDPOINT, R2_ACCESS_KEY_ID, "
                "and R2_SECRET_ACCESS_KEY must be set"
            )
        self._client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key_id,
            aws_secret_access_key=self.secret_access_key,
            region_name="auto",
            config=Config(signature_version="s3v4"),
        )
        return self._client

    def presign_put(
        self,
        bucket: BucketKind,
        key: str,
        content_type: str,
        expires_s: int = 900,
    ) -> str:
        """Generate a presigned PUT URL; public objects get immutable cache headers."""
        valid_key = _validate_key(key)
        params: dict[str, Any] = {
            "Bucket": self._resolve_bucket(bucket),
            "Key": valid_key,
            "ContentType": content_type,
        }
        if bucket == "public":
            params["CacheControl"] = PUBLIC_IMMUTABLE_CACHE_CONTROL
        return self._get_client().generate_presigned_url(
            "put_object",
            Params=params,
            ExpiresIn=expires_s,
        )

    def presign_get(
        self,
        bucket: BucketKind,
        key: str,
        expires_s: int = 900,
    ) -> str:
        """Generate a presigned GET URL for an object."""
        valid_key = _validate_key(key)
        params = {
            "Bucket": self._resolve_bucket(bucket),
            "Key": valid_key,
        }
        return self._get_client().generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=expires_s,
        )

    def put_bytes(
        self,
        bucket: BucketKind,
        key: str,
        data: bytes,
        content_type: str,
        cache_control: str | None = None,
    ) -> str:
        """Upload raw bytes to R2 and return the stored object key."""
        valid_key = _validate_key(key)
        params: dict[str, Any] = {
            "Bucket": self._resolve_bucket(bucket),
            "Key": valid_key,
            "Body": data,
            "ContentType": content_type,
        }
        if cache_control is not None:
            params["CacheControl"] = cache_control
        elif bucket == "public":
            params["CacheControl"] = PUBLIC_IMMUTABLE_CACHE_CONTROL
        self._get_client().put_object(**params)
        return valid_key

    def get_bytes(self, bucket: BucketKind, key: str) -> bytes | None:
        """Download raw bytes from R2, or return None when the object does not exist."""
        valid_key = _validate_key(key)
        try:
            response = self._get_client().get_object(
                Bucket=self._resolve_bucket(bucket),
                Key=valid_key,
            )
        except ClientError as exc:
            error_info = exc.response.get("Error", {})
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status_code == 404 or str(error_info.get("Code")) in (
                "404",
                "NoSuchKey",
                "NotFound",
            ):
                return None
            raise
        body = response["Body"]
        try:
            return body.read()
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()

    def head_object(self, bucket: BucketKind, key: str) -> dict[str, Any] | None:
        """Return object metadata dict, or None when the object does not exist."""
        valid_key = _validate_key(key)
        try:
            return self._get_client().head_object(
                Bucket=self._resolve_bucket(bucket),
                Key=valid_key,
            )
        except ClientError as exc:
            error_info = exc.response.get("Error", {})
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status_code == 404 or str(error_info.get("Code")) in (
                "404",
                "NoSuchKey",
                "NotFound",
            ):
                return None
            raise

    def delete_object(self, bucket: BucketKind, key: str) -> bool:
        """Delete an object from R2; returns False when the key is absent."""
        valid_key = _validate_key(key)
        try:
            self._get_client().delete_object(
                Bucket=self._resolve_bucket(bucket),
                Key=valid_key,
            )
            return True
        except ClientError as exc:
            error_info = exc.response.get("Error", {})
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status_code == 404 or str(error_info.get("Code")) in (
                "404",
                "NoSuchKey",
                "NotFound",
            ):
                return False
            raise

    def public_url(self, key: str) -> str:
        """Return the public CDN URL for an object in the public bucket."""
        valid_key = _validate_key(key)
        if not self.public_domain:
            raise RuntimeError("R2_PUBLIC_DOMAIN is not set")
        return f"{self.public_domain.rstrip('/')}/{valid_key}"
