import html
import logging
import os
from urllib.parse import quote

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

VIP_TRIGGERS = [
    "hire", "contract", "consulting", "job", "urgent", "emergency",
    "invest", "interview", "call me", "speak with human", "real person"
]


async def check_and_trigger_vip_takeover(
    db: AsyncSession,
    persona_id: str,
    persona_name: str,
    session_id: str,
    channel: str,
    user_message: str
) -> bool:
    """Checks if message contains VIP intent and triggers Telegram alert to the twin creator."""
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    admin_chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "").strip()
    app_url = os.environ.get("NEXT_PUBLIC_APP_URL", "http://localhost:3000").strip().rstrip("/")

    is_vip = any(trigger in user_message.lower() for trigger in VIP_TRIGGERS)
    if not is_vip or not bot_token or not admin_chat_id:
        return False

    # Check if session is already under takeover
    query = text("SELECT is_active FROM takeover_sessions WHERE session_id = :session_id")
    result = await db.execute(query, {"session_id": session_id})
    row = result.fetchone()

    if not row:
        insert_query = text("""
            INSERT INTO takeover_sessions (session_id, persona_id, channel, is_active, triggered_by)
            VALUES (:session_id, :persona_id, :channel, true, :triggered_by)
            ON CONFLICT (session_id) DO NOTHING
        """)
        await db.execute(insert_query, {
            "session_id": session_id,
            "persona_id": persona_id,
            "channel": channel,
            "triggered_by": user_message[:200]
        })
        await db.commit()

    # Send Rich Telegram Alert with 1-Click Takeover Button (HTML-escaped to prevent injection)
    takeover_url = f"{app_url}/dashboard/takeover/{quote(session_id, safe='')}"
    safe_name = html.escape(persona_name)
    safe_channel = html.escape(channel.upper())
    safe_session = html.escape(session_id)
    safe_message = html.escape(user_message[:500])
    alert_text = (
        f"🚨 <b>VIP Lead Alert for {safe_name}!</b>\n\n"
        f"<b>Channel:</b> #{safe_channel}\n"
        f"<b>Session ID:</b> <code>{safe_session}</code>\n"
        f"<b>User Said:</b> \"<i>{safe_message}</i>\"\n\n"
        f"AI auto-pilot paused. Click below to take over the conversation live:"
    )

    telegram_api = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": admin_chat_id,
        "text": alert_text,
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "⚡ Take Over Live in Browser", "url": takeover_url}]
            ]
        }
    }

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(telegram_api, json=payload)
        return True
    except Exception as exc:
        logger.warning("Failed to send Telegram VIP takeover alert (%s)", type(exc).__name__)
        return False
