"""Shared runtime environment and proxy-aware client IP helpers."""

from __future__ import annotations

import os
from typing import Any

_NON_PROD_ENVS = frozenset({"dev", "development", "local", "test"})
_PROD_ENVS = frozenset({"prod", "production"})


def get_env_name() -> str:
    """Return normalized environment name checking ENVIRONMENT then ENV."""
    raw = (os.environ.get("ENVIRONMENT", "") or os.environ.get("ENV", "")).strip().lower()
    return raw or "development"


def is_production(*, fail_closed: bool = True) -> bool:
    """Return True when running in production.

    When ``fail_closed`` is True (default for auth/webhook/cookie guards), an
    HTTPS ``NEXT_PUBLIC_APP_URL`` or any unrecognized env name is treated as prod.
    """
    if os.environ.get("NEXT_PUBLIC_APP_URL", "").strip().lower().startswith("https://"):
        return True
    env = (os.environ.get("ENVIRONMENT", "") or os.environ.get("ENV", "")).strip().lower()
    if fail_closed:
        return env not in _NON_PROD_ENVS
    return env in _PROD_ENVS


def extract_client_ip(request: Any) -> str:
    """Resolve client IP safely without trusting spoofed headers unless configured."""
    trust_proxy = os.environ.get("TRUST_PROXY_HEADERS", "").strip() == "1"
    headers = getattr(request, "headers", None)
    if trust_proxy and headers is not None:
        cf_ip = (headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip[:64]
        xff = (headers.get("x-forwarded-for") or "").strip()
        if xff:
            first = xff.split(",", 1)[0].strip()[:64]
            if first:
                return first
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client is not None else None
    return str(host)[:64] if host else "unknown"
