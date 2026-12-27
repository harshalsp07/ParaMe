"""Durable dead-letter queue for exhausted asynchronous side effects.

Captures permanently failed credit refunds and R2 object deletions so operators
or replay workers can reconcile state instead of losing work to log lines.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

DeadLetterKind = Literal["credit_refund", "r2_delete"]


def _sanitize_error(err: BaseException | str) -> str:
    raw = f"{type(err).__name__}: {err}" if isinstance(err, BaseException) else str(err)
    return " ".join(raw.split())[:240]


async def record_dead_letter(
    db: AsyncSession,
    *,
    kind: DeadLetterKind,
    ref_id: str,
    payload: dict[str, Any],
    last_error: BaseException | str,
    tenant_id: str | None = None,
    attempts: int = 3,
) -> str | None:
    """Persist a dead-letter row safely without raising into the caller response."""
    dl_id = str(uuid.uuid4())
    safe_ref = str(ref_id).strip()[:160] or dl_id
    safe_err = _sanitize_error(last_error)
    safe_attempts = max(1, int(attempts))
    safe_payload = json.dumps(payload, default=str)[:4096]
    try:
        await db.execute(
            text(
                """
                INSERT INTO side_effect_dead_letters (
                    id, tenant_id, kind, ref_id, payload, attempts, last_error, status
                )
                VALUES (
                    :id, :tid, :kind, :ref_id, CAST(:payload AS jsonb), :attempts, :last_error, 'pending'
                )
                """
            ),
            {
                "id": dl_id,
                "tid": str(tenant_id) if tenant_id else None,
                "kind": kind,
                "ref_id": safe_ref,
                "payload": safe_payload,
                "attempts": safe_attempts,
                "last_error": safe_err,
            },
        )
        await db.commit()
        return dl_id
    except Exception as exc:
        try:
            await db.rollback()
        except Exception:
            pass
        logger.critical(
            "Failed to persist dead-letter row kind=%s ref=%s: %s",
            kind,
            safe_ref,
            type(exc).__name__,
        )
        return None
