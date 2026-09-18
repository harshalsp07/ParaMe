"""Hardened omnichannel webhook routers (Telegram, WhatsApp, Discord)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import tempfile
import uuid
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from groq import AsyncGroq
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import AsyncSessionLocal
from services.brain import TokenEvent, TwinBrain, TwinBrainError
from services.redis_cache import shared_redis
from services.takeover import check_and_trigger_vip_takeover
from services.tts import TTSRouter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["Omnichannel Connectors"])

_default_tts_router = TTSRouter()


def get_brain() -> TwinBrain:
    return TwinBrain()


def get_tts_router() -> TTSRouter:
    return _default_tts_router


_NON_PROD_ENVS = frozenset({"dev", "development", "local", "test"})


def _is_production() -> bool:
    """Fail closed unless explicitly running in a non-production HTTP environment."""
    if os.environ.get("NEXT_PUBLIC_APP_URL", "").strip().lower().startswith("https://"):
        return True
    env = (os.environ.get("ENVIRONMENT", "") or os.environ.get("ENV", "")).strip().lower()
    return env not in _NON_PROD_ENVS


def format_omnichannel_session_id(channel: str, persona_id: Any, external_id: Any) -> str:
    """Build a persona-scoped session ID so distinct personas never collide."""
    return f"{channel.strip().lower()}:{persona_id}:{str(external_id).strip()}"


def _safe_compare_digest(actual: str | None, expected: str) -> bool:
    if not actual or not isinstance(actual, str):
        return False
    return hmac.compare_digest(actual.encode("utf-8"), expected.encode("utf-8"))


def _verify_telegram_secret(request: Request) -> None:
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not secret:
        if _is_production():
            raise HTTPException(status_code=401, detail="Webhook secret not configured")
        return
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
    if not _safe_compare_digest(provided, secret):
        raise HTTPException(status_code=401, detail="Invalid Telegram secret token")


def _verify_whatsapp_signature(request: Request, raw_body: bytes) -> None:
    secret = os.environ.get("WHATSAPP_APP_SECRET", "").strip()
    if not secret:
        if _is_production():
            raise HTTPException(status_code=401, detail="Webhook secret not configured")
        return
    provided = request.headers.get("X-Hub-Signature-256")
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    if not _safe_compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid WhatsApp signature")


def _verify_discord_signature(request: Request, raw_body: bytes) -> None:
    public_key_hex = os.environ.get("DISCORD_PUBLIC_KEY", "").strip()
    if not public_key_hex:
        if _is_production():
            raise HTTPException(status_code=401, detail="Discord public key not configured")
        return
    signature_hex = (request.headers.get("X-Signature-Ed25519") or "").strip()
    timestamp = request.headers.get("X-Signature-Timestamp")
    if not signature_hex or not timestamp:
        raise HTTPException(status_code=401, detail="Missing Discord signature headers")
    try:
        public_key_bytes = bytes.fromhex(public_key_hex)
        signature_bytes = bytes.fromhex(signature_hex)
        public_key = Ed25519PublicKey.from_public_bytes(public_key_bytes)
        public_key.verify(signature_bytes, timestamp.encode("utf-8") + raw_body)
    except (ValueError, InvalidSignature, Exception) as exc:
        raise HTTPException(status_code=401, detail="Invalid Discord signature") from exc


def is_valid_uuid(value: Any) -> bool:
    if value is None:
        return False
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


_PERSONA_SELECT_COLS = (
    "id, handle, display_name, bio, system_prompt, traits, "
    "social_links, active_voice_version"
)


async def resolve_persona(
    db: AsyncSession,
    *,
    channel: str,
    bot_username: str | None = None,
    phone_number_id: str | None = None,
    guild_id: str | None = None,
    fallback_handle: str | None = None,
) -> Any | None:
    """Resolve persona by channel mapping in social_links or fallback handle.

    Never returns a sentinel string like ``"default"`` for the UUID ``id`` column.
    """
    if channel == "telegram" and bot_username:
        res = await db.execute(
            text(
                f"SELECT {_PERSONA_SELECT_COLS} FROM personas "
                "WHERE LOWER(social_links->>'telegram_bot_username') = :val LIMIT 1"
            ),
            {"val": bot_username.strip().lower()},
        )
        row = res.fetchone()
        if row:
            return row

    if channel == "whatsapp" and phone_number_id:
        res = await db.execute(
            text(
                f"SELECT {_PERSONA_SELECT_COLS} FROM personas "
                "WHERE social_links->>'whatsapp_phone_number_id' = :val LIMIT 1"
            ),
            {"val": str(phone_number_id).strip()},
        )
        row = res.fetchone()
        if row:
            return row

    if channel == "discord" and guild_id:
        res = await db.execute(
            text(
                f"SELECT {_PERSONA_SELECT_COLS} FROM personas "
                "WHERE social_links->>'discord_guild_id' = :val LIMIT 1"
            ),
            {"val": str(guild_id).strip()},
        )
        row = res.fetchone()
        if row:
            return row

    handle = (
        fallback_handle
        if fallback_handle is not None
        else os.environ.get("DEFAULT_PERSONA_HANDLE", "harshal")
    ).strip().lower()
    if not handle:
        return None

    res = await db.execute(
        text(
            f"SELECT {_PERSONA_SELECT_COLS} FROM personas "
            "WHERE handle = :handle LIMIT 1"
        ),
        {"handle": handle},
    )
    return res.fetchone()


async def resolve_persona_id(
    db: AsyncSession,
    handle: str,
    channel: str,
) -> tuple[str | None, str | None]:
    persona = await resolve_persona(db, channel=channel, fallback_handle=handle)
    if persona is None:
        return None, None
    return str(persona.id), persona.display_name


async def _is_takeover_active(db: AsyncSession, session_id: str) -> bool:
    res = await db.execute(
        text("SELECT is_active FROM takeover_sessions WHERE session_id = :session_id LIMIT 1"),
        {"session_id": session_id},
    )
    row = res.fetchone()
    return bool(row and row.is_active)


async def _log_message(
    db: AsyncSession,
    *,
    persona_id: Any,
    channel: str,
    session_id: str,
    sender_type: str,
    message_text: str,
    is_audio: bool = False,
) -> None:
    if not is_valid_uuid(persona_id):
        return
    await db.execute(
        text(
            """
            INSERT INTO conversation_logs (
                persona_id, channel, session_id, sender_type, message_text, is_audio
            )
            VALUES (
                :persona_id, :channel, :session_id, :sender_type, :message_text, :is_audio
            )
            """
        ),
        {
            "persona_id": persona_id,
            "channel": channel,
            "session_id": session_id,
            "sender_type": sender_type,
            "message_text": message_text,
            "is_audio": is_audio,
        },
    )
    await db.commit()


async def generate_twin_response(
    db: AsyncSession,
    persona: Any,
    user_message: str,
    channel: str,
    *,
    session_id: str,
    history: list[dict[str, str]] | None = None,
) -> str:
    """Generate a response through TwinBrain (hybrid RAG + Gemini 2.5 Flash / Groq)."""
    brain = get_brain()
    chunks: list[str] = []
    try:
        async for ev in brain.respond(
            db, persona, history or [], user_message, channel, session_id
        ):
            if isinstance(ev, TokenEvent):
                chunks.append(ev.t)
        reply = "".join(chunks).strip()
        if reply:
            return reply
    except (TwinBrainError, Exception) as exc:
        logger.warning("TwinBrain error on channel=%s: %s", channel, type(exc).__name__)
    return f"Hey! I received your message on {channel.capitalize()}, thanks for reaching out!"


async def send_telegram_voice_reply(
    chat_id: int,
    text_content: str,
    *,
    db: AsyncSession | None = None,
    persona: Any | None = None,
) -> None:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        return
    try:
        tts_router = get_tts_router()
        if db is not None and persona is not None:
            tier = await tts_router.resolve_session_tier(db, persona)
            result = await tts_router.synth(db, text_content, persona, tier)
        else:
            result = await tts_router.synth_t3(text_content)

        is_mp3 = "mpeg" in (result.media_type or "").lower()
        filename = "voice.mp3" if is_mp3 else "voice.ogg"
        mime_type = "audio/mpeg" if is_mp3 else "audio/ogg"

        url = f"https://api.telegram.org/bot{bot_token}/sendVoice"
        files = {"voice": (filename, result.audio, mime_type)}
        data = {"chat_id": chat_id, "caption": text_content[:1024]}

        async with httpx.AsyncClient(timeout=20.0) as client:
            await client.post(url, data=data, files=files)
    except Exception as exc:
        logger.warning("Failed to send Telegram voice note: %s", type(exc).__name__)


async def transcribe_audio_with_groq(audio_bytes: bytes, filename: str = "audio.ogg") -> str:
    groq_api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not groq_api_key:
        return "Voice message received."
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name

        groq_client = AsyncGroq(api_key=groq_api_key)
        with open(tmp_path, "rb") as audio_file:
            transcription = await groq_client.audio.transcriptions.create(
                file=(filename, audio_file.read()),
                model="whisper-large-v3-turbo",
                response_format="text",
            )
        if isinstance(transcription, str):
            return transcription.strip() or "Voice message received."
        text_val = getattr(transcription, "text", None)
        return text_val.strip() if isinstance(text_val, str) and text_val.strip() else "Voice message received."
    except Exception as exc:
        logger.warning("Groq transcription error: %s", type(exc).__name__)
        return "Voice message received."
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


async def process_telegram_bg(
    chat_id: int,
    user_text: str,
    is_voice: bool = False,
    *,
    bot_username: str | None = None,
) -> None:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    async with AsyncSessionLocal() as db:
        persona = await resolve_persona(
            db, channel="telegram", bot_username=bot_username
        )
        if persona is None:
            logger.warning("No persona found for Telegram webhook (bot=%s)", bot_username)
            return

        persona_id = str(persona.id)
        if await shared_redis.is_kill_switch_active(persona_id):
            return
        session_id = format_omnichannel_session_id("telegram", persona_id, chat_id)
        await _log_message(
            db,
            persona_id=persona.id,
            channel="telegram",
            session_id=session_id,
            sender_type="user",
            message_text=user_text,
            is_audio=is_voice,
        )

        if await _is_takeover_active(db, session_id):
            return

        triggered = await check_and_trigger_vip_takeover(
            db, persona_id, persona.display_name, session_id, "telegram", user_text
        )
        if triggered:
            return

        reply_text = await generate_twin_response(
            db, persona, user_text, "telegram", session_id=session_id
        )
        await _log_message(
            db,
            persona_id=persona.id,
            channel="telegram",
            session_id=session_id,
            sender_type="persona",
            message_text=reply_text,
            is_audio=is_voice,
        )

        if is_voice:
            await send_telegram_voice_reply(chat_id, reply_text, db=db, persona=persona)
        elif bot_token:
            url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(url, json={"chat_id": chat_id, "text": reply_text})


@router.post("/telegram")
async def telegram_webhook(request: Request, bg_tasks: BackgroundTasks):
    _verify_telegram_secret(request)
    try:
        payload = await request.json()
    except ValueError:
        return {"status": "ignored"}
    message = payload.get("message", {}) if isinstance(payload, dict) else {}
    if not isinstance(message, dict):
        return {"status": "ignored"}
    chat_id = (message.get("chat") or {}).get("id") if isinstance(message.get("chat"), dict) else None
    user_text = message.get("text", "")

    if not chat_id:
        return {"status": "ignored"}

    via_bot = message.get("via_bot")
    bot_username = payload.get("bot_username") or (via_bot.get("username") if isinstance(via_bot, dict) else None)
    voice_obj = message.get("voice") or message.get("voice_note")
    is_voice = isinstance(voice_obj, dict) and bool(voice_obj.get("file_id"))

    if is_voice:
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        voice_file_id = voice_obj.get("file_id")
        if voice_file_id and bot_token:
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    file_info = await client.get(
                        f"https://api.telegram.org/bot{bot_token}/getFile",
                        params={"file_id": voice_file_id},
                    )
                    file_path = (
                        file_info.json().get("result", {}).get("file_path")
                        if file_info.status_code == 200
                        else None
                    )
                    if file_path:
                        audio_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
                        audio_resp = await client.get(audio_url)
                        if audio_resp.status_code == 200:
                            user_text = await transcribe_audio_with_groq(audio_resp.content, file_path)
            except Exception as exc:
                logger.warning("Telegram voice fetch error: %s", type(exc).__name__)
                user_text = "Voice message received."

    if user_text:
        bg_tasks.add_task(
            process_telegram_bg,
            chat_id,
            user_text,
            is_voice,
            bot_username=bot_username,
        )

    return {"status": "ok"}


@router.get("/whatsapp")
async def verify_whatsapp_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    verify_token = os.environ.get("WHATSAPP_VERIFY_TOKEN", "").strip()
    if not verify_token:
        return Response(content="Verification not configured", status_code=403)
    if hub_mode == "subscribe" and _safe_compare_digest(hub_verify_token, verify_token):
        return Response(content=hub_challenge or "", media_type="text/plain")
    return Response(content="Verification failed", status_code=403)


@router.post("/whatsapp")
async def whatsapp_webhook(request: Request, bg_tasks: BackgroundTasks):
    raw_body = await request.body()
    _verify_whatsapp_signature(request, raw_body)
    try:
        payload = json.loads(raw_body)
        entry = payload["entry"][0]["changes"][0]["value"]
        phone_number_id = entry.get("metadata", {}).get("phone_number_id")
        messages = entry.get("messages", [])
        if messages:
            msg = messages[0]
            from_phone = msg["from"]
            text_body = msg.get("text", {}).get("body", "")
            if text_body:
                bg_tasks.add_task(
                    process_whatsapp_bg,
                    from_phone,
                    text_body,
                    phone_number_id=phone_number_id,
                )
    except (ValueError, KeyError, IndexError, TypeError):
        pass
    return {"status": "received"}


async def process_whatsapp_bg(
    phone_number: str,
    user_text: str,
    *,
    phone_number_id: str | None = None,
) -> None:
    wa_token = os.environ.get("WHATSAPP_API_TOKEN", "").strip()
    wa_phone_id = (
        phone_number_id or os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
    ).strip()
    if not (wa_token and wa_phone_id):
        return

    async with AsyncSessionLocal() as db:
        persona = await resolve_persona(
            db, channel="whatsapp", phone_number_id=wa_phone_id
        )
        if persona is None:
            logger.warning("No persona found for WhatsApp phone_number_id=%s", wa_phone_id)
            return
        if await shared_redis.is_kill_switch_active(str(persona.id)):
            return

        session_id = format_omnichannel_session_id("whatsapp", persona.id, phone_number)

        await _log_message(
            db,
            persona_id=persona.id,
            channel="whatsapp",
            session_id=session_id,
            sender_type="user",
            message_text=user_text,
        )
        if await _is_takeover_active(db, session_id):
            return
        triggered = await check_and_trigger_vip_takeover(
            db, str(persona.id), persona.display_name, session_id, "whatsapp", user_text
        )
        if triggered:
            return

        reply_text = await generate_twin_response(
            db, persona, user_text, "whatsapp", session_id=session_id
        )
        await _log_message(
            db,
            persona_id=persona.id,
            channel="whatsapp",
            session_id=session_id,
            sender_type="persona",
            message_text=reply_text,
        )

    url = f"https://graph.facebook.com/v18.0/{wa_phone_id}/messages"
    headers = {"Authorization": f"Bearer {wa_token}"}
    data = {
        "messaging_product": "whatsapp",
        "to": phone_number,
        "type": "text",
        "text": {"body": reply_text},
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(url, headers=headers, json=data)


async def _discord_reply_bg(
    channel_id: str,
    content: str,
    *,
    guild_id: str | None = None,
) -> None:
    bot_token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    clean_channel_id = str(channel_id).strip()
    if not bot_token or not clean_channel_id.isdigit():
        return
    async with AsyncSessionLocal() as db:
        persona = await resolve_persona(db, channel="discord", guild_id=guild_id)
        if persona is None:
            logger.warning("No persona found for Discord guild_id=%s", guild_id)
            return
        if await shared_redis.is_kill_switch_active(str(persona.id)):
            return

        session_id = format_omnichannel_session_id("discord", persona.id, clean_channel_id)

        await _log_message(
            db,
            persona_id=persona.id,
            channel="discord",
            session_id=session_id,
            sender_type="user",
            message_text=content,
        )
        if await _is_takeover_active(db, session_id):
            return
        triggered = await check_and_trigger_vip_takeover(
            db, str(persona.id), persona.display_name, session_id, "discord", content
        )
        if triggered:
            return

        reply_text = await generate_twin_response(
            db, persona, content, "discord", session_id=session_id
        )
        await _log_message(
            db,
            persona_id=persona.id,
            channel="discord",
            session_id=session_id,
            sender_type="persona",
            message_text=reply_text,
        )

    url = f"https://discord.com/api/v10/channels/{clean_channel_id}/messages"
    headers = {
        "Authorization": f"Bot {bot_token}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(url, headers=headers, json={"content": reply_text})


@router.post("/discord")
async def discord_webhook(request: Request, bg_tasks: BackgroundTasks):
    raw_body = await request.body()
    _verify_discord_signature(request, raw_body)
    try:
        payload = json.loads(raw_body)
    except ValueError:
        return {"status": "ignored"}

    if payload.get("type") == 1:
        return {"type": 1}

    content = payload.get("content", "")
    channel_id = str(payload.get("channel_id") or "").strip()
    guild_id = payload.get("guild_id")
    bot_token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()

    if not content or not channel_id or not channel_id.isdigit() or not bot_token:
        return {"status": "ignored"}

    bg_tasks.add_task(_discord_reply_bg, channel_id, content, guild_id=guild_id)
    return {"status": "received"}
