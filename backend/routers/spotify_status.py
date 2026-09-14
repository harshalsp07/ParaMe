"""Non-blocking Spotify now-playing endpoint using refresh token flow."""

from __future__ import annotations

import logging
import os

import httpx
from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/spotify", tags=["Spotify"])


@router.get("/now-playing")
async def get_now_playing():
    client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("SPOTIFY_REFRESH_TOKEN", "").strip()
    if not all([client_id, client_secret, refresh_token]):
        return {"track": None, "artist": None, "isPlaying": False}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            token_resp = await client.post(
                "https://accounts.spotify.com/api/token",
                auth=(client_id, client_secret),
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
            )
            if token_resp.status_code != 200:
                return {"track": None, "artist": None, "isPlaying": False}
            access_token = str(token_resp.json().get("access_token") or "").strip()
            if not access_token:
                return {"track": None, "artist": None, "isPlaying": False}

            resp = await client.get(
                "https://api.spotify.com/v1/me/player/currently-playing",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code == 204 or resp.status_code != 200:
                return {"track": None, "artist": None, "isPlaying": False}
            current = resp.json()
            if not isinstance(current, dict) or not current.get("item"):
                return {"track": None, "artist": None, "isPlaying": False}

            item = current["item"]
            artists = item.get("artists") or []
            return {
                "track": item.get("name"),
                "artist": artists[0].get("name") if artists else None,
                "isPlaying": bool(current.get("is_playing", False)),
            }
    except Exception as exc:
        logger.debug("Spotify now-playing fetch skipped (%s)", type(exc).__name__)
        return {"track": None, "artist": None, "isPlaying": False}
