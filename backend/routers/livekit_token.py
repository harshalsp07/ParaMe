"""LiveKit token minting supporting Cloud and self-hosted deployments with agent dispatch."""

from __future__ import annotations

import json
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from livekit import api
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from routers.songs import (
    VISITOR_COOKIE_MAX_AGE_S,
    VISITOR_COOKIE_NAME,
    _is_production,
    issue_visitor_cookie,
    verify_visitor_cookie,
)
from services.env import extract_client_ip
from services.redis_cache import shared_redis
from services.turnstile import verify_turnstile_token

router = APIRouter(prefix="/api/livekit", tags=["LiveKit WebRTC"])

DEFAULT_AGENT_NAME = "parame-twin"
DEFAULT_SELFHOST_URL = "ws://localhost:7880"


class TokenRequest(BaseModel):
    handle: str
    room_name: str | None = None
    participant_name: str | None = None
    session_id: str | None = None
    turnstile_token: str | None = None


class TokenResponse(BaseModel):
    token: str
    room_name: str
    session_id: str
    livekit_url: str
    livekit_mode: str
    avatar_glb_url: str
    display_name: str
    bio: str | None = None


def _resolve_livekit_config() -> tuple[str, str, str, str, str]:
    api_key = os.environ.get("LIVEKIT_API_KEY", "").strip()
    api_secret = os.environ.get("LIVEKIT_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise HTTPException(status_code=503, detail="LiveKit is not configured")

    raw_url = (
        os.environ.get("LIVEKIT_URL", "").strip()
        or os.environ.get("NEXT_PUBLIC_LIVEKIT_URL", "").strip()
    )
    raw_mode = os.environ.get("LIVEKIT_MODE", "").strip().lower()
    if raw_mode in ("cloud", "selfhosted"):
        mode = raw_mode
    elif raw_url.startswith("wss://") and ".livekit.cloud" in raw_url:
        mode = "cloud"
    else:
        mode = "selfhosted"

    if not raw_url:
        if mode == "cloud":
            raise HTTPException(status_code=503, detail="LIVEKIT_URL is not configured")
        raw_url = DEFAULT_SELFHOST_URL

    agent_name = os.environ.get("LIVEKIT_AGENT_NAME", "").strip() or DEFAULT_AGENT_NAME
    return api_key, api_secret, raw_url, mode, agent_name


@router.post("/token", response_model=TokenResponse)
async def generate_livekit_token(
    req: TokenRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Generate an ephemeral WebRTC token with explicit RoomConfiguration agent dispatch."""
    api_key, api_secret, livekit_url, mode, agent_name = _resolve_livekit_config()
    handle = req.handle.strip().lower()
    client_ip = extract_client_ip(request)

    if not await verify_turnstile_token(req.turnstile_token, remote_ip=client_ip, expected_action="livekit_token"):
        raise HTTPException(status_code=403, detail="Bot verification failed")

    max_concurrent = int(os.environ.get("MAX_CONCURRENT_VOICE_CALLS", "5") or "5")
    if max_concurrent > 0:
        allowed = await shared_redis.incr_sliding_window(
            f"voice_slots:{handle}",
            limit=max_concurrent,
            window_s=60,
        )
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Voice lines are busy right now; switching to text chat.",
                    "fallback_mode": "text_chat",
                },
            )

    result = await db.execute(
        text(
            """
            SELECT id, handle, display_name, bio, avatar_glb_url, system_prompt, is_public
            FROM personas
            WHERE handle = :handle AND is_public = true
            LIMIT 1
            """
        ),
        {"handle": handle},
    )
    persona = result.fetchone()
    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")

    persona_id = str(persona.id)
    if await shared_redis.is_kill_switch_active(persona_id):
        raise HTTPException(status_code=403, detail="PERSONA_FROZEN")
    room_name = (req.room_name or "").strip() or f"room_{handle}_{uuid.uuid4().hex[:8]}"
    session_id = (req.session_id or "").strip() or room_name
    participant_identity = (
        (req.participant_name or "").strip() or f"visitor_{uuid.uuid4().hex[:6]}"
    )

    cookies = getattr(request, "cookies", None) or {}
    visitor_id = verify_visitor_cookie(cookies.get(VISITOR_COOKIE_NAME))
    new_visitor_cookie: str | None = None
    if not visitor_id:
        visitor_id, new_visitor_cookie = issue_visitor_cookie()

    dispatch_metadata = json.dumps(
        {
            "persona_handle": handle,
            "persona_id": persona_id,
            "session_id": session_id,
            "visitor_id": visitor_id,
        }
    )
    if new_visitor_cookie and hasattr(response, "set_cookie"):
        response.set_cookie(
            key=VISITOR_COOKIE_NAME,
            value=new_visitor_cookie,
            max_age=VISITOR_COOKIE_MAX_AGE_S,
            httponly=True,
            secure=_is_production(),
            samesite="lax",
            path="/",
        )
    room_config = api.RoomConfiguration(
        agents=[
            api.RoomAgentDispatch(
                agent_name=agent_name,
                metadata=dispatch_metadata,
            )
        ]
    )

    token = (
        api.AccessToken(api_key, api_secret)
        .with_identity(participant_identity)
        .with_name(participant_identity)
        .with_metadata(persona_id)
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .with_room_config(room_config)
        .to_jwt()
    )

    return TokenResponse(
        token=token,
        room_name=room_name,
        session_id=session_id,
        livekit_url=livekit_url,
        livekit_mode=mode,
        avatar_glb_url=persona.avatar_glb_url,
        display_name=persona.display_name,
        bio=persona.bio,
    )
