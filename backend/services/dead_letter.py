"""Durable dead-letter queue + background replay, backoff, and retention pruning worker.

Captures permanently failed credit refunds and R2 object deletions so operators
or the leader-locked background worker can reconcile state safely without losing
work or violating NOBYPASSRLS tenant isolation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.tenant import set_tenant_local
from services.credits import refund_credits
from services.storage import R2Storage
from services.telemetry import telemetry

logger = logging.getLogger(__name__)

DeadLetterKind = Literal["credit_refund", "r2_delete"]
MAX_BACKOFF_SECONDS = 3600


def _sanitize_error(err: BaseException | str) -> str:
    raw = f"{type(err).__name__}: {err}" if isinstance(err, BaseException) else str(err)
    return " ".join(raw.split())[:240]


def compute_backoff_seconds(attempts: int, *, jitter_s: int | None = None) -> int:
    """Compute bounded exponential backoff in seconds with optional deterministic jitter."""
    exp = min(max(1, int(attempts)), 7)
    base = min(MAX_BACKOFF_SECONDS, 30 * (2**exp))
    if jitter_s is None:
        jitter = random.randint(0, max(1, base // 10))
    else:
        jitter = max(0, int(jitter_s))
    return min(MAX_BACKOFF_SECONDS, base + jitter)


async def _purge_r2_object(storage_key: str) -> bool:
    """Delete a dead-lettered object key from public or private R2 buckets."""
    storage = R2Storage()
    if await asyncio.to_thread(storage.delete_object, "public", storage_key):
        return True
    return await asyncio.to_thread(storage.delete_object, "private", storage_key)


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


async def _replay_single_row(db: AsyncSession, row: Any) -> None:
    kind = str(getattr(row, "kind", ""))
    raw_payload = getattr(row, "payload", None)
    if isinstance(raw_payload, str):
        payload = json.loads(raw_payload)
    elif isinstance(raw_payload, dict):
        payload = raw_payload
    else:
        payload = {}

    if kind == "credit_refund":
        tenant_id = str(getattr(row, "tenant_id", "") or "").strip()
        credits = int(payload.get("credits") or 0)
        if not tenant_id or credits <= 0:
            raise ValueError("invalid credit_refund dead-letter payload")
        await refund_credits(
            db,
            tenant_id=tenant_id,
            credits=credits,
            job_id=str(getattr(row, "ref_id", "")),
            reason=str(payload.get("reason") or "DLQ auto-refund replay"),
        )
        return

    if kind == "r2_delete":
        storage_key = str(payload.get("storage_key") or "").strip()
        if not storage_key:
            raise ValueError("invalid r2_delete dead-letter payload")
        await _purge_r2_object(storage_key)
        return

    raise ValueError(f"unsupported dead-letter kind: {kind}")


async def replay_due_dead_letters(
    db: AsyncSession,
    *,
    limit: int = 20,
) -> dict[str, int]:
    """Claim due pending dead-letter rows with SKIP LOCKED and replay them once."""
    stats = {"claimed": 0, "resolved": 0, "retried": 0, "abandoned": 0}
    res = await db.execute(
        text("SELECT * FROM claim_due_dead_letters(:limit)"),
        {"limit": max(1, min(int(limit), 100))},
    )
    rows = res.fetchall()
    stats["claimed"] = len(rows)
    if not rows:
        await db.commit()
        return stats

    now = datetime.now(timezone.utc)
    for row in rows:
        dl_id = str(getattr(row, "id"))
        kind = str(getattr(row, "kind", ""))
        ref_id = str(getattr(row, "ref_id", ""))
        tenant_id = getattr(row, "tenant_id", None)
        attempts = max(1, int(getattr(row, "attempts", 1) or 1))
        max_attempts = max(1, int(getattr(row, "max_attempts", 8) or 8))
        try:
            if tenant_id:
                await set_tenant_local(db, tenant_id)
            await _replay_single_row(db, row)
            await db.execute(
                text(
                    """
                    UPDATE side_effect_dead_letters
                    SET status = 'resolved',
                        resolved_at = :now,
                        updated_at = :now
                    WHERE id = :id
                    """
                ),
                {"id": dl_id, "now": now},
            )
            stats["resolved"] += 1
        except Exception as exc:
            next_attempts = attempts + 1
            safe_err = _sanitize_error(exc)
            if next_attempts >= max_attempts:
                await db.execute(
                    text(
                        """
                        UPDATE side_effect_dead_letters
                        SET status = 'abandoned',
                            attempts = :attempts,
                            last_error = :last_error,
                            updated_at = :now
                        WHERE id = :id
                        """
                    ),
                    {
                        "id": dl_id,
                        "status": "abandoned",
                        "attempts": next_attempts,
                        "last_error": safe_err,
                        "now": now,
                    },
                )
                telemetry.emit_log(
                    {
                        "event": "dead_letter_abandoned",
                        "category": "security_audit",
                        "dead_letter_id": dl_id,
                        "kind": kind,
                        "ref_id": ref_id,
                        "tenant_id": str(tenant_id) if tenant_id else None,
                        "attempts": next_attempts,
                        "error": safe_err,
                    }
                )
                stats["abandoned"] += 1
            else:
                backoff_s = compute_backoff_seconds(next_attempts)
                next_at = now + timedelta(seconds=backoff_s)
                await db.execute(
                    text(
                        """
                        UPDATE side_effect_dead_letters
                        SET status = 'pending',
                            attempts = :attempts,
                            last_error = :last_error,
                            next_attempt_at = :next_at,
                            updated_at = :now
                        WHERE id = :id
                        """
                    ),
                    {
                        "id": dl_id,
                        "status": "pending",
                        "attempts": next_attempts,
                        "last_error": safe_err,
                        "next_at": next_at,
                        "now": now,
                    },
                )
                stats["retried"] += 1

    await db.commit()
    return stats


async def prune_dead_letters(
    db: AsyncSession,
    *,
    resolved_days: int = 30,
    abandoned_days: int = 90,
    tenant_id: str | uuid.UUID | None = None,
) -> int:
    """Delete terminal dead-letter rows past their retention windows."""
    if tenant_id is not None:
        await set_tenant_local(db, tenant_id)
    res_resolved = await db.execute(
        text(
            """
            DELETE FROM side_effect_dead_letters
            WHERE status = 'resolved'
              AND updated_at < NOW() - make_interval(days => :days)
            """
        ),
        {"days": max(1, int(resolved_days))},
    )
    res_abandoned = await db.execute(
        text(
            """
            DELETE FROM side_effect_dead_letters
            WHERE status = 'abandoned'
              AND updated_at < NOW() - make_interval(days => :days)
            """
        ),
        {"days": max(1, int(abandoned_days))},
    )
    await db.commit()
    return int(res_resolved.rowcount or 0) + int(res_abandoned.rowcount or 0)
