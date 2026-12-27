"""Dodo Payments integration: SDK + zero-dep httpx REST & Standard Webhooks HMAC fallback."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any

import httpx

DODO_WEBHOOK_TOLERANCE_S = 300
_DODO_API_BASES = {
    "test_mode": "https://test.dodopayments.com",
    "live_mode": "https://live.dodopayments.com",
}


def _dodo_base_url() -> str:
    env = (os.environ.get("DODO_ENVIRONMENT", "test_mode").strip() or "test_mode").lower()
    return _DODO_API_BASES.get(env, _DODO_API_BASES["test_mode"])


def _build_dodo_client() -> Any:
    api_key = os.environ.get("DODO_PAYMENTS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("DODO_PAYMENTS_API_KEY is not configured")
    webhook_key = os.environ.get("DODO_PAYMENTS_WEBHOOK_KEY", "").strip() or None
    env = os.environ.get("DODO_ENVIRONMENT", "test_mode").strip() or "test_mode"
    from dodopayments import AsyncDodoPayments  # type: ignore[import-not-found]

    return AsyncDodoPayments(
        bearer_token=api_key,
        webhook_key=webhook_key,
        environment=env,
    )


def _decode_webhook_secret(secret: str) -> bytes:
    raw = secret.strip()
    if raw.startswith("whsec_"):
        b64_part = raw[len("whsec_") :]
        try:
            return base64.b64decode(b64_part)
        except Exception as exc:
            raise ValueError("Invalid base64 Dodo webhook secret") from exc
    return raw.encode("utf-8")


def _verify_standard_webhook(
    raw_body_bytes: bytes,
    headers: dict[str, str],
    secret: str,
    *,
    now: float | None = None,
    tolerance_s: int = DODO_WEBHOOK_TOLERANCE_S,
) -> dict[str, Any]:
    """Verify Standard Webhooks HMAC-SHA256 signature (used by Dodo Payments)."""
    lower_headers = {k.lower(): v for k, v in headers.items()}
    webhook_id = (lower_headers.get("webhook-id") or "").strip()
    webhook_ts = (lower_headers.get("webhook-timestamp") or "").strip()
    webhook_sig = (lower_headers.get("webhook-signature") or "").strip()
    if not (webhook_id and webhook_ts and webhook_sig):
        raise ValueError("Missing Standard Webhooks headers")

    try:
        ts_val = int(webhook_ts)
    except ValueError as exc:
        raise ValueError("Invalid webhook-timestamp header") from exc

    ref_now = time.time() if now is None else now
    if abs(ref_now - ts_val) > tolerance_s:
        raise ValueError("Stale or future webhook timestamp")

    key_bytes = _decode_webhook_secret(secret)
    signed_content = f"{webhook_id}.{webhook_ts}.".encode("utf-8") + raw_body_bytes
    expected_b64 = base64.b64encode(
        hmac.new(key_bytes, signed_content, hashlib.sha256).digest()
    ).decode("ascii")

    matched = False
    for candidate in webhook_sig.split(" "):
        parts = candidate.strip().split(",", 1)
        if len(parts) == 2 and parts[0] == "v1":
            if hmac.compare_digest(parts[1], expected_b64):
                matched = True
                break
    if not matched:
        raise ValueError("Invalid webhook signature")

    parsed = json.loads(raw_body_bytes.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Webhook payload must be a JSON object")
    return parsed


def unwrap_dodo_webhook(
    raw_body_bytes: bytes,
    headers: dict[str, str],
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Verify & decode Dodo webhook strictly from raw request bytes."""
    if not isinstance(raw_body_bytes, (bytes, bytearray)):
        raise TypeError("raw_body_bytes must be raw bytes")
    payload = bytes(raw_body_bytes)
    if client is not None:
        return client.webhooks.unwrap(payload, headers=headers)
    webhook_key = os.environ.get("DODO_PAYMENTS_WEBHOOK_KEY", "").strip()
    if not webhook_key:
        raise RuntimeError("DODO_PAYMENTS_WEBHOOK_KEY is not configured")
    return _verify_standard_webhook(payload, headers, webhook_key)


async def create_checkout_session(
    *,
    product_id: str,
    customer_email: str | None = None,
    return_url: str | None = None,
    metadata: dict[str, str] | None = None,
    idempotency_key: str | None = None,
    client: Any = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"product_cart": [{"product_id": product_id, "quantity": 1}]}
    if customer_email:
        payload["customer"] = {"email": customer_email}
    if return_url:
        payload["return_url"] = return_url
    if metadata:
        payload["metadata"] = dict(metadata)

    if client is not None:
        session = await client.checkout_sessions.create(**payload)
        return session if isinstance(session, dict) else {"checkout_url": getattr(session, "checkout_url", None)}

    try:
        sdk = _build_dodo_client()
    except ModuleNotFoundError:
        api_key = os.environ.get("DODO_PAYMENTS_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("DODO_PAYMENTS_API_KEY is not configured")
        req_headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        if idempotency_key:
            req_headers["Idempotency-Key"] = idempotency_key[:128]
        owns = http_client is None
        hc = http_client or httpx.AsyncClient(timeout=15.0)
        try:
            resp = await hc.post(f"{_dodo_base_url()}/checkouts", headers=req_headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {"checkout_url": None}
        finally:
            if owns:
                await hc.aclose()

    session = await sdk.checkout_sessions.create(**payload)
    return session if isinstance(session, dict) else {"checkout_url": getattr(session, "checkout_url", None)}


async def ingest_voice_minute_usage(
    *,
    event_id: str,
    customer_id: str,
    minutes: float,
    client: Any = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Emit idempotent metered voice usage via SDK or Dodo REST API."""
    event = {
        "event_id": event_id,
        "customer_id": customer_id,
        "event_name": "voice.minute",
        "metadata": {"minutes": round(float(minutes), 3)},
    }
    if client is not None:
        return await client.usage_events.ingest(events=[event])
    try:
        sdk = _build_dodo_client()
    except ModuleNotFoundError:
        api_key = os.environ.get("DODO_PAYMENTS_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("DODO_PAYMENTS_API_KEY is not configured")
        owns = http_client is None
        hc = http_client or httpx.AsyncClient(timeout=10.0)
        try:
            resp = await hc.post(
                f"{_dodo_base_url()}/events/ingest",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"events": [event]},
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {"ingested_count": 1}
        finally:
            if owns:
                await hc.aclose()
    return await sdk.usage_events.ingest(events=[event])
