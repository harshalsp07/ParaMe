"""Dodo Payments SDK integration: checkout sessions, raw-byte webhook unwrap, and usage_events.ingest."""

from __future__ import annotations

import os
from typing import Any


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


def unwrap_dodo_webhook(
    raw_body_bytes: bytes,
    headers: dict[str, str],
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Verify & decode Dodo webhook strictly from raw request bytes."""
    if not isinstance(raw_body_bytes, (bytes, bytearray)):
        raise TypeError("raw_body_bytes must be raw bytes")
    sdk = client or _build_dodo_client()
    return sdk.webhooks.unwrap(bytes(raw_body_bytes), headers=headers)


async def create_checkout_session(
    *,
    product_id: str,
    customer_email: str | None = None,
    return_url: str | None = None,
    metadata: dict[str, str] | None = None,
    client: Any = None,
) -> dict[str, Any]:
    sdk = client or _build_dodo_client()
    payload: dict[str, Any] = {"product_cart": [{"product_id": product_id, "quantity": 1}]}
    if customer_email:
        payload["customer"] = {"email": customer_email}
    if return_url:
        payload["return_url"] = return_url
    if metadata:
        payload["metadata"] = dict(metadata)
    session = await sdk.checkout_sessions.create(**payload)
    return session if isinstance(session, dict) else {"checkout_url": getattr(session, "checkout_url", None)}


async def ingest_voice_minute_usage(
    *,
    event_id: str,
    customer_id: str,
    minutes: float,
    client: Any = None,
) -> dict[str, Any]:
    """Emit idempotent metered voice usage via client.usage_events.ingest(events=[...])."""
    sdk = client or _build_dodo_client()
    event = {
        "event_id": event_id,
        "customer_id": customer_id,
        "event_name": "voice.minute",
        "metadata": {"minutes": round(float(minutes), 3)},
    }
    return await sdk.usage_events.ingest(events=[event])
