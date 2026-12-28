"""Cloudflare Turnstile verification helper (canonical siteverify with hostname/action checks)."""

from __future__ import annotations

import logging
import os

import httpx

from services.env import is_production

logger = logging.getLogger(__name__)

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
MAX_TURNSTILE_TOKEN_LENGTH = 2048
_warned_unset_prod = False


async def verify_turnstile_token(
    token: str | None,
    *,
    remote_ip: str | None = None,
    expected_action: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Verify a Turnstile response token; returns True when Turnstile is disabled."""
    global _warned_unset_prod
    secret = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
    if not secret:
        if is_production(fail_closed=False) and not _warned_unset_prod:
            _warned_unset_prod = True
            logger.warning("TURNSTILE_SECRET_KEY is unset in production; bot protection is bypassed.")
        return True
    clean_token = (token or "").strip()
    if not clean_token:
        logger.warning("Turnstile rejected: missing_token (expected_action=%s)", expected_action or "<any>")
        return False
    if len(clean_token) > MAX_TURNSTILE_TOKEN_LENGTH:
        logger.warning("Turnstile rejected: token_too_long len=%d", len(clean_token))
        return False

    payload = {"secret": secret, "response": clean_token}
    # Optional remoteip binding: default off because dual-stack IPv4/IPv6 users
    # frequently solve the Turnstile challenge on IPv6 and hit the API on IPv4.
    verify_remote_ip = os.environ.get("TURNSTILE_VERIFY_REMOTEIP", "").strip() == "1"
    if verify_remote_ip and remote_ip and remote_ip != "unknown":
        payload["remoteip"] = remote_ip

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http_client.post(TURNSTILE_VERIFY_URL, data=payload)
        resp.raise_for_status()
        data = resp.json()
        if not (isinstance(data, dict) and data.get("success") is True):
            error_codes = data.get("error-codes") if isinstance(data, dict) else None
            reported_host = data.get("hostname") if isinstance(data, dict) else None
            logger.warning(
                "Turnstile rejected by siteverify: error_codes=%s host=%s expected_action=%s remote_ip_sent=%s",
                error_codes,
                reported_host or "<missing>",
                expected_action or "<any>",
                "remoteip" in payload,
            )
            return False
        if expected_action:
            reported_action = str(data.get("action") or "").strip()
            if reported_action != expected_action:
                logger.warning("Turnstile action mismatch: expected=%s got=%s", expected_action, reported_action or "<missing>")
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
