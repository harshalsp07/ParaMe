"""Daily/Weekly Twin Brief via Resend + Telegram VIP lead alert helper."""

from __future__ import annotations

import html as html_lib
import os
from typing import Any

import httpx


def build_twin_brief_html(
    *,
    display_name: str,
    conversations: int,
    unanswered_questions: list[str],
) -> str:
    safe_name = html_lib.escape(display_name)
    items_html = (
        "".join(f"<li>{html_lib.escape(q)}</li>" for q in unanswered_questions[:10])
        if unanswered_questions
        else "<li>No unanswered questions right now.</li>"
    )
    return (
        f"<h2>{safe_name} — ParaMe Twin Brief</h2>"
        f"<p><strong>Conversations:</strong> {int(conversations)}</p>"
        f"<h3>Unanswered Questions to Review</h3><ul>{items_html}</ul>"
        "<p>Answer them in your dashboard to teach your twin immediately.</p>"
    )


async def send_resend_digest(
    *,
    to_email: str,
    subject: str,
    html: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    from_email = os.environ.get("RESEND_FROM_EMAIL", "ParaMe <noreply@noreply.harshalsp.com>").strip()
    if not api_key:
        return {"sent": False, "reason": "not_configured"}

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await http_client.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"from": from_email, "to": [to_email], "subject": subject, "html": html},
        )
        return {"sent": 200 <= resp.status_code < 300, "status_code": resp.status_code}
    finally:
        if owns:
            await http_client.aclose()


async def send_telegram_vip_alert(
    message: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "").strip()
    if not (bot_token and chat_id):
        return False
    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=5.0)
    try:
        resp = await http_client.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": message[:4000]},
        )
        return 200 <= resp.status_code < 300
    finally:
        if owns:
            await http_client.aclose()
