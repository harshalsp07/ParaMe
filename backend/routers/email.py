"""Email inbound webhook and owner-authenticated outbound sending via Resend."""

from __future__ import annotations

import logging
import os

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import AsyncSessionLocal, get_db
from routers.omnichannel import (
    _is_production,
    _safe_compare_digest,
    generate_twin_response,
    resolve_persona,
)
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.redis_cache import shared_redis

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/email", tags=["Email"])


def _verify_email_webhook_secret(request: Request) -> None:
    secret = os.environ.get("RESEND_WEBHOOK_SECRET", "").strip()
    if not secret:
        if _is_production():
            raise HTTPException(status_code=401, detail="Webhook secret not configured")
        return
    provided = request.headers.get("X-Webhook-Secret")
    if not _safe_compare_digest(provided, secret):
        raise HTTPException(status_code=401, detail="Invalid email webhook secret")


async def _process_email_bg(
    from_email: str,
    subject: str,
    text_body: str,
    *,
    persona_handle: str | None = None,
) -> None:
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    from_addr = os.environ.get("RESEND_FROM_EMAIL", "ParaMe <noreply@noreply.harshalsp.com>").strip()
    if not resend_key:
        return

    async with AsyncSessionLocal() as db:
        persona = await resolve_persona(
            db, channel="email", fallback_handle=persona_handle
        )
        if persona is None:
            logger.warning("No persona found for inbound email")
            return
        if await shared_redis.is_kill_switch_active(str(persona.id)):
            return

        reply_text = await generate_twin_response(
            db, persona, text_body, "email", session_id=f"email:{from_email}"
        )

    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {resend_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": from_addr,
                "to": from_email,
                "subject": f"Re: {subject}",
                "text": reply_text,
            },
        )


@router.post("/inbound")
async def email_webhook(request: Request, bg_tasks: BackgroundTasks):
    _verify_email_webhook_secret(request)
    if not os.environ.get("RESEND_API_KEY", "").strip():
        raise HTTPException(status_code=501, detail="RESEND_API_KEY not configured")

    try:
        payload = await request.json()
    except ValueError:
        return {"status": "ignored"}
    if not isinstance(payload, dict):
        return {"status": "ignored"}
    from_email = payload.get("from", "")
    subject = payload.get("subject", "")
    text_body = payload.get("text", "") or payload.get("html", "")

    if not isinstance(from_email, str) or not isinstance(text_body, str) or not from_email.strip() or not text_body.strip():
        return {"status": "ignored"}
    if not isinstance(subject, str):
        subject = ""

    persona_handle = payload.get("persona_handle")
    if persona_handle is not None and not isinstance(persona_handle, str):
        persona_handle = None
    bg_tasks.add_task(
        _process_email_bg,
        from_email,
        subject,
        text_body,
        persona_handle=persona_handle,
    )
    return {"status": "received"}


@router.post("/send")
async def send_email(
    request: Request,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    from_addr = os.environ.get("RESEND_FROM_EMAIL", "ParaMe <noreply@noreply.harshalsp.com>").strip()
    if not resend_key:
        raise HTTPException(status_code=501, detail="RESEND_API_KEY not configured")

    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object")

    persona_handle = payload.get("persona_handle")
    to = payload.get("to")
    subject = payload.get("subject", "ParaMe Notification")
    body = payload.get("body")

    if not isinstance(persona_handle, str) or not persona_handle.strip():
        raise HTTPException(status_code=400, detail="persona_handle is required")
    if not isinstance(to, str) or not to.strip() or "@" not in to.strip():
        raise HTTPException(status_code=400, detail="to must be a valid email address")
    if not isinstance(body, str) or not body.strip():
        raise HTTPException(status_code=400, detail="body must be a non-empty string")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=400, detail="subject must be a non-empty string")

    await require_persona_owner(db, persona_handle.strip().lower(), user)

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {resend_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": from_addr,
                "to": to.strip(),
                "subject": subject.strip(),
                "text": body.strip(),
            },
        )
    if resp.status_code >= 400:
        logger.warning("Resend send failed with status=%s", resp.status_code)
        raise HTTPException(status_code=502, detail="Failed to send email via Resend")
    return resp.json()
