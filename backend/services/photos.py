"""Google Photos Picker API integration (replaces removed photoslibrary.readonly scope)."""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)

GOOGLE_PHOTOS_PICKER_SCOPE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly"
PICKER_API_BASE = "https://photospicker.googleapis.com/v1"


async def get_google_photos_oauth_url(state: str) -> str:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    redirect_uri = os.environ.get(
        "GOOGLE_REDIRECT_URI",
        "http://localhost:3000/api/auth/callback/google",
    ).strip()
    if not client_id:
        return ""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GOOGLE_PHOTOS_PICKER_SCOPE,
        "state": state,
        "access_type": "offline",
        "prompt": "consent",
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


async def exchange_google_code(code: str) -> dict[str, Any] | None:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get(
        "GOOGLE_REDIRECT_URI",
        "http://localhost:3000/api/auth/callback/google",
    ).strip()
    if not all([client_id, client_secret, redirect_uri]):
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception as exc:
        logger.warning("Google OAuth error (%s)", type(exc).__name__)
    return None


async def create_picker_session(
    access_token: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http_client.post(
            f"{PICKER_API_BASE}/sessions",
            headers={"Authorization": f"Bearer {access_token}"},
            json={},
        )
        if resp.status_code == 200:
            return resp.json()
    except Exception as exc:
        logger.warning("Google Photos Picker session create failed (%s)", type(exc).__name__)
    finally:
        if owns:
            await http_client.aclose()
    return None


async def list_picker_media_items(
    access_token: str,
    session_id: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Fetch user-selected photo items from a Picker session, skipping videos cleanly."""
    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http_client.get(
            f"{PICKER_API_BASE}/mediaItems",
            headers={"Authorization": f"Bearer {access_token}"},
            params={"sessionId": session_id, "pageSize": 50},
        )
        if resp.status_code != 200:
            return []
        items = resp.json().get("mediaItems", [])
        return [
            item
            for item in items
            if isinstance(item, dict) and str(item.get("type", "PHOTO")).upper() == "PHOTO"
        ]
    except Exception as exc:
        logger.warning("Google Photos Picker list failed (%s)", type(exc).__name__)
        return []
    finally:
        if owns:
            await http_client.aclose()


async def download_picker_image(
    access_token: str,
    base_url: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> bytes | None:
    """Download selected image at w1600-h1600 with Bearer header before 60-min baseUrl expiry."""
    if not base_url:
        return None
    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=15.0)
    try:
        resp = await http_client.get(
            f"{base_url}=w1600-h1600",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if resp.status_code == 200:
            return resp.content
    except Exception as exc:
        logger.warning("Google Photos Picker download failed (%s)", type(exc).__name__)
    finally:
        if owns:
            await http_client.aclose()
    return None


async def delete_picker_session(
    access_token: str,
    session_id: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> None:
    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=10.0)
    try:
        await http_client.delete(
            f"{PICKER_API_BASE}/sessions/{session_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except Exception as exc:
        logger.warning("Google Photos Picker session delete failed (%s)", type(exc).__name__)
    finally:
        if owns:
            await http_client.aclose()
