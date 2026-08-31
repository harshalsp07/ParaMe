"""Shared Modal resources, validation, auth, R2 S3, audio, and HMAC webhook helpers.

All heavy/optional dependencies (`modal`, `boto3`, `httpx`) are imported lazily so
pure-Python contract tests run cleanly without Modal installed or cloud credentials.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

WEIGHTS_VOLUME_NAME = "parame-weights"
SECRETS_NAME = "parame-secrets"
WEIGHTS_MOUNT_PATH = "/weights"

DEFAULT_PUBLIC_BUCKET = "parame-public"
DEFAULT_PRIVATE_BUCKET = "parame-private"
OPUS_MEDIA_TYPE = "audio/ogg; codecs=opus"

INTERNAL_SECRET_HEADER = "X-Internal-Secret"
WEBHOOK_SIGNATURE_HEADER = "X-ParaMe-Signature"
MAX_TEXT_LEN = 2000

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")
_WHITESPACE_RE = re.compile(r"\s")


def validate_handle(handle: str) -> str:
    """Validate and normalize a persona handle for safe use in R2 keys and cache paths."""
    if not isinstance(handle, str) or not handle:
        raise ValueError("handle must be a non-empty string")
    if handle != handle.strip() or _WHITESPACE_RE.search(handle):
        raise ValueError("handle must not contain whitespace")
    if "/" in handle or "\\" in handle or ".." in handle or "\x00" in handle:
        raise ValueError("handle contains forbidden path characters")
    normalized = handle.lower()
    if not _HANDLE_RE.fullmatch(normalized):
        raise ValueError("handle contains invalid characters")
    return normalized


def validate_version(version: int) -> int:
    """Validate a positive integer voice model version (rejecting booleans and strings)."""
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("version must be a positive integer")
    return version


def validate_text(raw_text: str, *, max_len: int = MAX_TEXT_LEN) -> str:
    """Validate synthesis text is non-empty and within the safety length limit."""
    if not isinstance(raw_text, str):
        raise ValueError("text must be a string")
    clean = raw_text.strip()
    if not clean:
        raise ValueError("text must be non-empty")
    if len(clean) > max_len:
        raise ValueError(f"text exceeds maximum length of {max_len} characters")
    return clean


def validate_r2_key(key: str) -> str:
    """Reject traversal sequences, leading/trailing slashes, backslashes, NUL, and whitespace."""
    if not isinstance(key, str) or not key:
        raise ValueError("R2 key must be a non-empty string")
    if key.startswith("/") or key.endswith("/"):
        raise ValueError("R2 key must not start or end with '/'")
    if _WHITESPACE_RE.search(key):
        raise ValueError("R2 key must not contain whitespace")
    if "\\" in key or "\x00" in key or ".." in key or "//" in key:
        raise ValueError("R2 key contains forbidden path characters")
    return key


def piper_model_keys(handle: str, version: int) -> tuple[str, str]:
    """Return R2 object keys for a persona's Piper ONNX model and JSON config."""
    clean_handle = validate_handle(handle)
    clean_version = validate_version(version)
    prefix = f"voice/{clean_handle}/piper/v{clean_version}"
    return (
        validate_r2_key(f"{prefix}/model.onnx"),
        validate_r2_key(f"{prefix}/model.onnx.json"),
    )


def s1mini_ref_keys(handle: str, count: int = 3) -> list[tuple[str, str]]:
    """Return R2 object key pairs (wav, txt) for zero-shot S1-mini reference audio."""
    clean_handle = validate_handle(handle)
    if isinstance(count, bool) or not isinstance(count, int) or count < 1 or count > 10:
        raise ValueError("count must be an integer between 1 and 10")
    return [
        (
            validate_r2_key(f"voice/{clean_handle}/refs/ref_{idx}.wav"),
            validate_r2_key(f"voice/{clean_handle}/refs/ref_{idx}.txt"),
        )
        for idx in range(1, count + 1)
    ]


def verify_internal_secret(
    header_value: str | None,
    *,
    expected: str | None = None,
) -> tuple[int, str] | None:
    """Validate X-Internal-Secret using UTF-8 constant-time comparison.

    Returns ``None`` on success, or ``(status_code, detail)`` on failure:
    - 503 if ``INTERNAL_API_SECRET`` is unset/empty (fail closed)
    - 401 if header is missing, empty, mismatched, or fails strict UTF-8 encoding
    """
    configured = (
        expected if expected is not None else os.environ.get("INTERNAL_API_SECRET", "")
    )
    configured = configured.strip() if isinstance(configured, str) else ""
    if not configured:
        return (503, "INTERNAL_API_SECRET not configured")
    if not isinstance(header_value, str) or not header_value:
        return (401, "Invalid internal secret")
    try:
        candidate_bytes = header_value.encode("utf-8", errors="strict")
        expected_bytes = configured.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return (401, "Invalid internal secret")
    if not hmac.compare_digest(candidate_bytes, expected_bytes):
        return (401, "Invalid internal secret")
    return None


def make_internal_secret_dependency():
    """Return a FastAPI dependency that enforces X-Internal-Secret on every call."""
    from fastapi import Header, HTTPException

    def _require_internal_secret(
        x_internal_secret: str | None = Header(default=None, alias=INTERNAL_SECRET_HEADER),
    ) -> None:
        failure = verify_internal_secret(x_internal_secret)
        if failure is not None:
            status_code, detail = failure
            raise HTTPException(status_code=status_code, detail=detail)

    return _require_internal_secret


def sign_payload(secret: str, body: bytes) -> str:
    """Compute hex HMAC-SHA256 matching ``backend/services/jobs.py:sign_payload``."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def post_webhook(
    url: str,
    payload: dict[str, Any],
    *,
    secret: str | None = None,
    client: Any | None = None,
    timeout_s: float = 30.0,
) -> Any:
    """POST a JSON webhook signed with ``X-ParaMe-Signature: sha256=<hex>``."""
    configured = (
        secret if secret is not None else os.environ.get("MODAL_WEBHOOK_SECRET", "")
    )
    configured = configured.strip() if isinstance(configured, str) else ""
    if not configured:
        raise ValueError("MODAL_WEBHOOK_SECRET is not configured")

    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signature = sign_payload(configured, body)
    headers = {
        "Content-Type": "application/json",
        WEBHOOK_SIGNATURE_HEADER: f"sha256={signature}",
    }

    if client is not None:
        return client.post(url, content=body, headers=headers, timeout=timeout_s)

    import httpx

    with httpx.Client(timeout=timeout_s) as http_client:
        return http_client.post(url, content=body, headers=headers, timeout=timeout_s)


def _is_not_found_error(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    code = str(response.get("Error", {}).get("Code", ""))
    return status == 404 or code in ("NoSuchKey", "NotFound", "404")


class R2Client:
    """Minimal S3-compatible Cloudflare R2 helper for Modal worker containers."""

    def __init__(
        self,
        *,
        public_bucket: str | None = None,
        private_bucket: str | None = None,
        endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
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
            endpoint_url if endpoint_url is not None else os.environ.get("R2_ENDPOINT")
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
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not (self.endpoint_url and self.access_key_id and self.secret_access_key):
            raise RuntimeError(
                "R2 is not configured: R2_ENDPOINT, R2_ACCESS_KEY_ID, and "
                "R2_SECRET_ACCESS_KEY must be set"
            )
        import boto3
        from botocore.config import Config

        self._client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key_id,
            aws_secret_access_key=self.secret_access_key,
            region_name="auto",
            config=Config(signature_version="s3v4"),
        )
        return self._client

    def get_bytes(self, bucket: str, key: str) -> bytes | None:
        """Read object bytes from R2, returning ``None`` on 404/NoSuchKey."""
        clean_key = validate_r2_key(key)
        client = self._get_client()
        try:
            resp = client.get_object(Bucket=bucket, Key=clean_key)
        except Exception as exc:
            if _is_not_found_error(exc):
                return None
            raise
        body = resp["Body"]
        try:
            return body.read()
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()

    def download_file(self, bucket: str, key: str, dest_path: Path) -> bool:
        """Atomically download an R2 object to ``dest_path``; return False if missing."""
        data = self.get_bytes(bucket, key)
        if data is None:
            return False
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(dest_path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp_name, dest_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return True

    def put_bytes(
        self,
        bucket: str,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        cache_control: str | None = None,
    ) -> str:
        """Upload bytes to R2 and return the validated key."""
        clean_key = validate_r2_key(key)
        params: dict[str, Any] = {
            "Bucket": bucket,
            "Key": clean_key,
            "Body": data,
            "ContentType": content_type,
        }
        if cache_control is not None:
            params["CacheControl"] = cache_control
        self._get_client().put_object(**params)
        return clean_key


SOFT_LIMIT_KNEE = 0.85
SOFT_LIMIT_CEILING_DBTP = -1.0
SOFT_LIMIT_CEILING = 10.0 ** (SOFT_LIMIT_CEILING_DBTP / 20.0)


def soft_limit_pcm_float(
    samples: Any,
    *,
    knee: float = SOFT_LIMIT_KNEE,
    ceiling: float = SOFT_LIMIT_CEILING,
) -> Any:
    """Apply a gentle tanh soft-knee limiter with -1 dBTP headroom.

    Values below ``knee`` pass through untouched; hotter peaks are smoothly
    compressed toward ``ceiling`` so decoded speech never hard-clips.
    """
    ceiling = min(1.0, max(0.1, float(ceiling)))
    knee = min(max(0.0, float(knee)), ceiling)
    span = max(1e-9, ceiling - knee)

    def _limit(value: float) -> float:
        val = float(value)
        if not math.isfinite(val):
            return 0.0
        mag = abs(val)
        if mag <= knee:
            return val
        limited = knee + span * math.tanh((mag - knee) / span)
        return math.copysign(min(ceiling, limited), val)

    # Pure-Python/fake-array fallback for lightweight contract tests.
    if hasattr(samples, "_map"):
        limited_values = samples._map(_limit)
        try:
            return type(samples)(limited_values, getattr(samples, "dtype", "float32"))
        except TypeError:
            return limited_values
    try:
        import numpy as np  # type: ignore[import-not-found]

        if isinstance(samples, np.ndarray):
            arr = samples.astype(np.float32, copy=False)
            mag = np.abs(arr)
            over = mag > knee
            if not bool(np.any(over)):
                return arr
            limited = np.copysign(
                np.minimum(ceiling, knee + span * np.tanh((mag - knee) / span)),
                arr,
            )
            return np.where(over, limited, arr).astype(np.float32)
    except ImportError:
        pass
    if isinstance(samples, (int, float)):
        return _limit(float(samples))
    return [_limit(x) for x in samples]


def encode_pcm_to_ogg_opus(
    pcm_int16: bytes,
    sample_rate: int,
    channels: int = 1,
    *,
    bitrate: str = "64k",
    ffmpeg_bin: str = "ffmpeg",
    timeout_s: float = 15.0,
) -> bytes:
    """Encode raw signed 16-bit little-endian PCM bytes to Ogg/Opus via ffmpeg."""
    if not pcm_int16:
        raise ValueError("pcm_int16 must be non-empty")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError("sample_rate must be a positive integer")
    if channels not in (1, 2):
        raise ValueError("channels must be 1 or 2")

    cmd = [
        ffmpeg_bin,
        "-loglevel",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-i",
        "pipe:0",
        "-c:a",
        "libopus",
        "-b:a",
        bitrate,
        "-application",
        "audio",
        "-ar",
        "48000",
        "-vbr",
        "on",
        "-f",
        "ogg",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=pcm_int16,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Ogg/Opus encoding failed") from exc

    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("Ogg/Opus encoding failed")
    return proc.stdout


def get_weights_volume():
    """Return the shared Modal Volume caching HuggingFace checkpoints."""
    import modal

    return modal.Volume.from_name(WEIGHTS_VOLUME_NAME, create_if_missing=True)


def get_modal_secret():
    """Return the shared Modal Secret holding R2 and webhook/internal auth secrets."""
    import modal

    return modal.Secret.from_name(SECRETS_NAME)
