"""Cloudflare Turnstile verification helper (safe no-op when TURNSTILE_SECRET_KEY is unset)."""

from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_warned_unset_prod = False


async def verify_turnstile_token(
    token: str | None,
    *,
    remote_ip: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Verify a Turnstile response token; returns True when Turnstile is disabled."""
    global _warned_unset_prod
    secret = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
    if not secret:
        is_prod = (
            os.environ.get("ENVIRONMENT", "").strip().lower() in ("prod", "production")
            or os.environ.get("ENV", "").strip().lower() in ("prod", "production")
            or os.environ.get("NEXT_PUBLIC_APP_URL", "").strip().lower().startswith("https://")
        )
        if is_prod and not _warned_unset_prod:
            _warned_unset_prod = True
            logger.warning("TURNSTILE_SECRET_KEY is unset in production; bot protection is bypassed.")
        return True
    clean_token = (token or "").strip()
    if not clean_token:
        return False

    payload = {"secret": secret, "response": clean_token}
    if remote_ip:
        payload["remoteip"] = remote_ip

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=5.0)
    try:
        resp = await http_client.post(TURNSTILE_VERIFY_URL, data=payload)
        resp.raise_for_status()
        data = resp.json()
        if not (isinstance(data, dict) and data.get("success") is True):
            return False
        allowed_hosts_raw = os.environ.get("TURNSTILE_HOSTNAMES", "").strip()
        if allowed_hosts_raw:
            allowed_hosts = {h.strip().lower() for h in allowed_hosts_raw.split(",") if h.strip()}
            reported_host = str(data.get("hostname") or "").strip().lower()
            if allowed_hosts and reported_host not in allowed_hosts:
                logger.warning("Turnstile hostname rejected: %s", reported_host or "<missing>")
                return False
        return True
    except Exception as exc:
        logger.warning("Turnstile verification failed (%s)", type(exc).__name__)
        return False
    finally:
        if owns:
            await http_client.aclose()
