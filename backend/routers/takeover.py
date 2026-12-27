"""Owner-authenticated live takeover API (history, reply, LiveKit token, release)."""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from livekit import api as lk_api
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from routers.livekit_token import _resolve_livekit_config
from services.auth import ClerkUser, require_clerk_user
from services.redis_cache import shared_redis

TAKEOVER_LEASE_TTL_S = 1800


async def acquire_takeover_lease(session_id: str, owner_sub: str) -> bool:
    """Atomically acquire human ownership lease in Redis so in-flight AI yields immediately."""
    lock_key = f"takeover_lease_lock:{session_id}"
    lease_key = f"takeover_lease:{session_id}"
    existing = await shared_redis.get_json(lease_key)
    if isinstance(existing, dict) and existing.get("owner") == "human":
        if existing.get("by") == owner_sub:
            await shared_redis.set_json(
                lease_key,
                {"owner": "human", "by": owner_sub},
                ttl_s=TAKEOVER_LEASE_TTL_S,
            )
            return True
        return False
    acquired = await shared_redis.acquire_lock(lock_key, ttl_s=10)
    if not acquired:
        return False
    try:
        current = await shared_redis.get_json(lease_key)
        if isinstance(current, dict) and current.get("owner") == "human" and current.get("by") != owner_sub:
            return False
        await shared_redis.set_json(
            lease_key,
            {"owner": "human", "by": owner_sub},
            ttl_s=TAKEOVER_LEASE_TTL_S,
        )
        return True
    finally:
        await shared_redis.delete(lock_key)


async def release_takeover_lease(session_id: str) -> None:
    await shared_redis.delete(f"takeover_lease:{session_id}")

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/takeover", tags=["Human Takeover"])


class TakeoverMessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


def _parse_scoped_session(session_id: str) -> tuple[str | None, str | None, str | None]:
    """Parse ``channel:persona_uuid:external_id`` when present."""
    parts = session_id.split(":", 2)
    if len(parts) != 3:
        return None, None, None
    channel, raw_pid, external_id = parts
    try:
        uuid.UUID(raw_pid)
    except ValueError:
        return None, None, None
    if not external_id:
        return None, None, None
    return channel.strip().lower(), raw_pid, external_id


def _extract_external_id(channel: str, session_id: str) -> str:
    """Return external recipient ID from scoped ``channel:persona_id:external_id`` IDs."""
    parsed_channel, _pid, external_id = _parse_scoped_session(session_id)
    if parsed_channel == (channel or "").strip().lower() and external_id:
        return external_id
    return session_id


async def _load_owned_session(
    db: AsyncSession,
    session_id: str,
    user: ClerkUser,
) -> Any:
    res = await db.execute(
        text(
            """
            SELECT t.session_id, t.persona_id, t.channel, t.is_active,
                   t.triggered_by, t.created_at, t.updated_at,
                   p.handle AS persona_handle, p.display_name, p.clerk_user_id
            FROM takeover_sessions t
            JOIN personas p ON p.id = t.persona_id
            WHERE t.session_id = :session_id
            LIMIT 1
            """
        ),
        {"session_id": session_id},
    )
    row = res.fetchone()

    if not row:
        _parsed_ch, scoped_pid, _ext = _parse_scoped_session(session_id)
        if scoped_pid is not None:
            fallback_res = await db.execute(
                text(
                    """
                    SELECT c.session_id, c.persona_id, c.channel, false AS is_active,
                           NULL AS triggered_by, c.created_at, c.created_at AS updated_at,
                           p.handle AS persona_handle, p.display_name, p.clerk_user_id
                    FROM conversation_logs c
                    JOIN personas p ON p.id = c.persona_id
                    WHERE c.session_id = :session_id
                      AND c.persona_id = :persona_id
                    ORDER BY c.created_at DESC
                    LIMIT 1
                    """
                ),
                {"session_id": session_id, "persona_id": uuid.UUID(scoped_pid)},
            )
            row = fallback_res.fetchone()
        else:
            fallback_res = await db.execute(
                text(
                    """
                    SELECT c.session_id, c.persona_id, c.channel, false AS is_active,
                           NULL AS triggered_by, c.created_at, c.created_at AS updated_at,
                           p.handle AS persona_handle, p.display_name, p.clerk_user_id
                    FROM conversation_logs c
                    JOIN personas p ON p.id = c.persona_id
                    WHERE c.session_id = :session_id
                    ORDER BY c.created_at ASC
                    LIMIT 1
                    """
                ),
                {"session_id": session_id},
            )
            row = fallback_res.fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Takeover session not found")

    if not row.clerk_user_id or row.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized for this takeover session")

    return row


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


async def _dispatch_channel_reply(channel: str, session_id: str, message_text: str) -> bool:
    norm = (channel or "web").strip().lower()
    if norm == "web":
        return True

    external_id = _extract_external_id(norm, session_id).strip()
    if not external_id:
        return False

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if norm == "telegram":
                token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
                if not token:
                    return False
                if not external_id.lstrip("-").isdigit():
                    logger.warning("Refusing non-numeric Telegram chat_id for takeover dispatch")
                    return False
                chat_id = int(external_id)
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": message_text},
                )
                return resp.status_code < 400

            if norm == "whatsapp":
                token = os.environ.get("WHATSAPP_API_TOKEN", "").strip()
                phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
                if not (token and phone_id):
                    return False
                resp = await client.post(
                    f"https://graph.facebook.com/v18.0/{phone_id}/messages",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "messaging_product": "whatsapp",
                        "to": external_id,
                        "type": "text",
                        "text": {"body": message_text},
                    },
                )
                return resp.status_code < 400

            if norm == "discord":
                token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
                if not token:
                    return False
                if not external_id.isdigit():
                    logger.warning("Refusing non-numeric Discord channel_id for takeover dispatch")
                    return False
                resp = await client.post(
                    f"https://discord.com/api/v10/channels/{external_id}/messages",
                    headers={
                        "Authorization": f"Bot {token}",
                        "Content-Type": "application/json",
                    },
                    json={"content": message_text},
                )
                return resp.status_code < 400
    except httpx.HTTPError as exc:
        logger.warning("Takeover dispatch failed channel=%s: %s", norm, type(exc).__name__)
        return False

    return False


@router.get("/{session_id}")
async def get_takeover_session(
    session_id: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return takeover session metadata and ordered conversation history."""
    session = await _load_owned_session(db, session_id, user)
    msg_res = await db.execute(
        text(
            """
            SELECT id, sender_type, message_text, channel, is_audio, audio_url, created_at
            FROM conversation_logs
            WHERE session_id = :session_id
              AND persona_id = :persona_id
            ORDER BY created_at ASC
            """
        ),
        {"session_id": session_id, "persona_id": session.persona_id},
    )
    messages = [
        {
            "id": str(r.id),
            "sender_type": r.sender_type,
            "message_text": r.message_text,
            "channel": r.channel,
            "is_audio": bool(getattr(r, "is_audio", False)),
            "audio_url": getattr(r, "audio_url", None),
            "created_at": _iso(r.created_at),
        }
        for r in msg_res.fetchall()
    ]
    return {
        "session_id": session.session_id,
        "persona_id": str(session.persona_id),
        "persona_handle": session.persona_handle,
        "display_name": session.display_name,
        "channel": session.channel,
        "is_active": bool(session.is_active),
        "triggered_by": getattr(session, "triggered_by", None),
        "created_at": _iso(getattr(session, "created_at", None)),
        "updated_at": _iso(getattr(session, "updated_at", None)),
        "messages": messages,
    }


@router.post("/{session_id}/token")
async def mint_owner_takeover_token(
    session_id: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Mint an owner LiveKit JWT without spawning AI, and pause AI autopilot."""
    session = await _load_owned_session(db, session_id, user)
    api_key, api_secret, livekit_url, mode, _agent_name = _resolve_livekit_config()
    await acquire_takeover_lease(session_id, user.sub)

    await db.execute(
        text(
            """
            INSERT INTO takeover_sessions (session_id, persona_id, channel, is_active, triggered_by)
            VALUES (:session_id, :persona_id, :channel, true, 'manual_takeover')
            ON CONFLICT (session_id) DO UPDATE
            SET is_active = true, updated_at = NOW()
            """
        ),
        {
            "session_id": session_id,
            "persona_id": session.persona_id,
            "channel": session.channel,
        },
    )
    await db.commit()

    owner_identity = f"owner_{session.persona_handle}_{uuid.uuid4().hex[:6]}"

    token = (
        lk_api.AccessToken(api_key, api_secret)
        .with_identity(owner_identity)
        .with_name(session.display_name)
        .with_metadata(str(session.persona_id))
        .with_grants(
            lk_api.VideoGrants(
                room_join=True,
                room=session_id,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .to_jwt()
    )
    return {
        "token": token,
        "room_name": session_id,
        "session_id": session_id,
        "livekit_url": livekit_url,
        "livekit_mode": mode,
        "display_name": session.display_name,
    }


@router.post("/{session_id}/message")
async def send_takeover_message(
    session_id: str,
    payload: TakeoverMessageRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Log a human takeover reply and deliver it to the session's active channel."""
    session = await _load_owned_session(db, session_id, user)
    clean_text = payload.text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="text must be non-empty")
    await acquire_takeover_lease(session_id, user.sub)

    await db.execute(
        text(
            """
            INSERT INTO takeover_sessions (session_id, persona_id, channel, is_active, triggered_by)
            VALUES (:session_id, :persona_id, :channel, true, 'manual_takeover')
            ON CONFLICT (session_id) DO UPDATE
            SET is_active = true, updated_at = NOW()
            """
        ),
        {
            "session_id": session_id,
            "persona_id": session.persona_id,
            "channel": session.channel,
        },
    )
    insert_res = await db.execute(
        text(
            """
            INSERT INTO conversation_logs (
                persona_id, channel, session_id, sender_type, message_text, is_audio
            )
            VALUES (
                :persona_id, :channel, :session_id, 'human_takeover', :message_text, false
            )
            RETURNING id, created_at
            """
        ),
        {
            "persona_id": session.persona_id,
            "channel": session.channel,
            "session_id": session_id,
            "message_text": clean_text,
        },
    )
    row = insert_res.fetchone()
    await db.commit()

    delivered = await _dispatch_channel_reply(session.channel, session_id, clean_text)
    return {
        "status": "sent",
        "id": str(row.id) if row else None,
        "session_id": session_id,
        "channel": session.channel,
        "sender_type": "human_takeover",
        "message_text": clean_text,
        "created_at": _iso(row.created_at) if row else None,
        "delivered": delivered,
    }


@router.post("/{session_id}/release")
async def release_takeover(
    session_id: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Release the session back to AI autopilot."""
    await _load_owned_session(db, session_id, user)
    await db.execute(
        text(
            """
            UPDATE takeover_sessions
            SET is_active = false, updated_at = NOW()
            WHERE session_id = :session_id
            """
        ),
        {"session_id": session_id},
    )
    await db.commit()
    await release_takeover_lease(session_id)
    return {
        "status": "released",
        "session_id": session_id,
        "is_active": False,
    }


@router.get("/{session_id}/whisper/stream")
async def stream_whisper_copilot(
    session_id: str,
    emotion: str = "neutral",
    eot_prob: float = 0.0,
    visitor_id: str | None = None,
    verified_live_human: bool = False,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Owner-only SSE endpoint surfacing visitor memory, sentiment & live reply suggestions."""
    from services.memory_os import load_visitor_relationship
    from services.whisper_copilot import build_whisper_payload

    session = await _load_owned_session(db, session_id, user)
    msg_res = await db.execute(
        text(
            """
            SELECT message_text
            FROM conversation_logs
            WHERE session_id = :session_id AND persona_id = :persona_id AND sender_type = 'user'
            ORDER BY created_at DESC
            LIMIT 1
            """
        ),
        {"session_id": session_id, "persona_id": session.persona_id},
    )
    latest = msg_res.fetchone()
    relationship = await load_visitor_relationship(
        db,
        str(session.persona_id),
        visitor_id or getattr(session, "visitor_id", None),
    )
    payload = build_whisper_payload(
        session_id=session_id,
        visitor_message=str(latest.message_text) if latest else "",
        relationship=relationship,
        emotion_label=emotion,
        eot_prob=eot_prob,
        display_name=str(getattr(session, "display_name", "the creator")),
        verified_live_human=verified_live_human,
    )

    async def _gen():
        yield f"data: {json.dumps(payload)}\n\n"

    return StreamingResponse(_gen(), media_type="text/event-stream")
