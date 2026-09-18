"""Owner-scoped visitor analytics backed purely by existing Postgres tables."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner

router = APIRouter(prefix="/api/metrics", tags=["Analytics"])


@router.get("/insights")
async def get_visitor_insights(
    handle: str = Query(..., min_length=1, max_length=50),
    days: int = Query(default=30, ge=1, le=90),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return session, channel, song-play, and gap insights for an owner's persona."""
    persona = await require_persona_owner(db, handle.strip().lower(), user)
    if getattr(persona, "tenant_id", None):
        await set_tenant_local(db, persona.tenant_id)
    since = datetime.now(timezone.utc) - timedelta(days=days)

    totals_res = await db.execute(
        text(
            """
            SELECT
                COUNT(DISTINCT session_id) AS sessions_total,
                COUNT(*) AS messages_total
            FROM conversation_logs
            WHERE persona_id = :pid
              AND created_at >= :since
            """
        ),
        {"pid": persona.id, "since": since},
    )
    totals_row = totals_res.fetchone()

    channels_res = await db.execute(
        text(
            """
            SELECT COALESCE(channel, 'web') AS channel, COUNT(DISTINCT session_id) AS cnt
            FROM conversation_logs
            WHERE persona_id = :pid
              AND created_at >= :since
            GROUP BY COALESCE(channel, 'web')
            ORDER BY cnt DESC
            """
        ),
        {"pid": persona.id, "since": since},
    )
    channels = [
        {"channel": str(r.channel), "count": int(r.cnt or 0)}
        for r in channels_res.fetchall()
    ]

    daily_res = await db.execute(
        text(
            """
            SELECT DATE_TRUNC('day', created_at)::date AS day, COUNT(DISTINCT session_id) AS cnt
            FROM conversation_logs
            WHERE persona_id = :pid
              AND created_at >= :since
            GROUP BY day
            ORDER BY day ASC
            """
        ),
        {"pid": persona.id, "since": since},
    )
    daily_sessions: list[dict[str, Any]] = []
    for r in daily_res.fetchall():
        day_val = getattr(r, "day", None)
        daily_sessions.append(
            {
                "date": day_val.isoformat() if hasattr(day_val, "isoformat") else str(day_val),
                "count": int(r.cnt or 0),
            }
        )

    plays_res = await db.execute(
        text(
            """
            SELECT COALESCE(SUM(plays), 0) AS plays_total
            FROM songs
            WHERE persona_id = :pid
            """
        ),
        {"pid": persona.id},
    )
    plays_row = plays_res.fetchone()

    gaps_res = await db.execute(
        text(
            """
            SELECT COUNT(*) AS cnt
            FROM unanswered_questions
            WHERE persona_id = :pid
              AND status = 'open'
            """
        ),
        {"pid": persona.id},
    )
    gaps_row = gaps_res.fetchone()

    return {
        "handle": str(persona.handle),
        "window_days": days,
        "sessions_total": int(getattr(totals_row, "sessions_total", 0) or 0) if totals_row else 0,
        "messages_total": int(getattr(totals_row, "messages_total", 0) or 0) if totals_row else 0,
        "channels": channels,
        "song_plays_total": int(getattr(plays_row, "plays_total", 0) or 0) if plays_row else 0,
        "open_question_gaps": int(getattr(gaps_row, "cnt", 0) or 0) if gaps_row else 0,
        "daily_sessions": daily_sessions,
    }
