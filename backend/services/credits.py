"""Double-entry idempotent GPU credit ledger (reserve -> commit or auto-refund)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.tenant import set_tenant_local

LedgerEntryType = Literal["grant", "purchase", "reserve", "commit", "refund", "adjust"]


class InsufficientCreditsError(RuntimeError):
    """Raised when a tenant lacks enough available GPU credits for a reservation."""


@dataclass(frozen=True)
class LedgerMutationResult:
    applied: bool
    duplicate: bool
    entry_type: LedgerEntryType
    delta_credits: int
    balance_after: int
    idempotency_key: str


async def get_credit_balance(db: AsyncSession, tenant_id: str | uuid.UUID) -> int:
    await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            SELECT balance_after
            FROM credit_ledger
            WHERE tenant_id = :tid
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """
        ),
        {"tid": str(tenant_id)},
    )
    row = res.fetchone()
    if row is None or getattr(row, "balance_after", None) is None:
        return 0
    return int(row.balance_after)


async def _find_by_idempotency_key(db: AsyncSession, idempotency_key: str) -> Any:
    res = await db.execute(
        text(
            """
            SELECT entry_type, delta_credits, balance_after, idempotency_key
            FROM credit_ledger
            WHERE idempotency_key = :ikey
            LIMIT 1
            """
        ),
        {"ikey": idempotency_key},
    )
    return res.fetchone()


async def lock_tenant_ledger(db: AsyncSession, tenant_id: str | uuid.UUID) -> str | None:
    """Acquire a transaction-scoped row lock on the tenant to prevent concurrent double-spends.

    Returns the tenant's current `plan_tier` when a tenant row exists, or None otherwise.
    """
    await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            SELECT id, plan_tier
            FROM tenants
            WHERE id = :tid
            FOR UPDATE
            """
        ),
        {"tid": str(tenant_id)},
    )
    row = res.fetchone()
    if row is None:
        return None
    raw_tier = getattr(row, "plan_tier", None)
    return str(raw_tier).strip().lower() if raw_tier else "free"


async def apply_ledger_entry(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    entry_type: LedgerEntryType,
    delta_credits: int,
    idempotency_key: str,
    description: str = "",
    ref_job_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> LedgerMutationResult:
    """Append an idempotent entry to the double-entry credit ledger.

    Takes a per-tenant `FOR UPDATE` row lock before reading balance so concurrent
    reservations with distinct idempotency keys cannot double-spend the same balance.
    """
    clean_key = idempotency_key.strip()
    if not clean_key:
        raise ValueError("idempotency_key is required")

    await lock_tenant_ledger(db, tenant_id)

    existing = await _find_by_idempotency_key(db, clean_key)
    if existing is not None:
        return LedgerMutationResult(
            applied=False,
            duplicate=True,
            entry_type=existing.entry_type,
            delta_credits=int(existing.delta_credits),
            balance_after=int(existing.balance_after),
            idempotency_key=str(existing.idempotency_key),
        )

    current = await get_credit_balance(db, tenant_id)
    new_balance = current + int(delta_credits)
    if new_balance < 0:
        raise InsufficientCreditsError(
            f"Need {abs(delta_credits)} credits but only {current} available."
        )

    res = await db.execute(
        text(
            """
            INSERT INTO credit_ledger (
                tenant_id, entry_type, delta_credits, balance_after,
                idempotency_key, ref_job_id, description, metadata
            )
            VALUES (
                :tid, :entry_type, :delta, :balance_after,
                :ikey, :ref_job_id, :description, CAST(:metadata AS jsonb)
            )
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING balance_after
            """
        ),
        {
            "tid": str(tenant_id),
            "entry_type": entry_type,
            "delta": int(delta_credits),
            "balance_after": new_balance,
            "ikey": clean_key,
            "ref_job_id": ref_job_id,
            "description": description[:240],
            "metadata": json.dumps(metadata or {}),
        },
    )
    row = res.fetchone()
    if row is None:
        dup = await _find_by_idempotency_key(db, clean_key)
        bal = int(dup.balance_after) if dup is not None else current
        return LedgerMutationResult(
            applied=False,
            duplicate=True,
            entry_type=entry_type,
            delta_credits=int(delta_credits),
            balance_after=bal,
            idempotency_key=clean_key,
        )

    return LedgerMutationResult(
        applied=True,
        duplicate=False,
        entry_type=entry_type,
        delta_credits=int(delta_credits),
        balance_after=int(row.balance_after),
        idempotency_key=clean_key,
    )


async def grant_credits(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    credits: int,
    idempotency_key: str,
    entry_type: Literal["grant", "purchase"] = "grant",
    description: str = "Credits granted",
    metadata: dict[str, Any] | None = None,
) -> LedgerMutationResult:
    if credits <= 0:
        raise ValueError("credits must be positive")
    return await apply_ledger_entry(
        db,
        tenant_id=tenant_id,
        entry_type=entry_type,
        delta_credits=credits,
        idempotency_key=idempotency_key,
        description=description,
        metadata=metadata,
    )


async def reserve_credits(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    credits: int,
    job_id: str,
    description: str = "GPU job credit reservation",
) -> LedgerMutationResult:
    if credits <= 0:
        raise ValueError("credits must be positive")
    return await apply_ledger_entry(
        db,
        tenant_id=tenant_id,
        entry_type="reserve",
        delta_credits=-credits,
        idempotency_key=f"reserve:{job_id}",
        ref_job_id=job_id,
        description=description,
    )


async def commit_credits(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    job_id: str,
    description: str = "GPU job completed",
) -> LedgerMutationResult:
    """Zero-delta settlement marker confirming reserved credits are permanently consumed."""
    return await apply_ledger_entry(
        db,
        tenant_id=tenant_id,
        entry_type="commit",
        delta_credits=0,
        idempotency_key=f"commit:{job_id}",
        ref_job_id=job_id,
        description=description,
    )


async def refund_credits(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    credits: int,
    job_id: str,
    reason: str = "Auto-refund on failed GPU job",
) -> LedgerMutationResult:
    if credits <= 0:
        raise ValueError("credits must be positive")
    return await apply_ledger_entry(
        db,
        tenant_id=tenant_id,
        entry_type="refund",
        delta_credits=credits,
        idempotency_key=f"refund:{job_id}",
        ref_job_id=job_id,
        description=reason,
    )


async def settle_job_credits(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    job_id: str,
    status: str,
    reserved_credits: int,
) -> LedgerMutationResult | None:
    """Commit reserved credits on completion or auto-refund once on failure/cancellation."""
    if reserved_credits <= 0:
        return None
    norm = (status or "").strip().lower()
    if norm == "completed":
        return await commit_credits(db, tenant_id=tenant_id, job_id=job_id)
    if norm in ("failed", "cancelled"):
        return await refund_credits(
            db,
            tenant_id=tenant_id,
            credits=reserved_credits,
            job_id=job_id,
            reason=f"Auto-refund on GPU job {norm}",
        )
    return None


async def reserve_for_tenant_job(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID | None,
    credits: int,
    job_id: str,
    description: str,
    starter_credits: int = 100,
) -> int:
    """Lock the tenant ledger, ensure Free-tier starter credits once, and reserve atomically.

    Returns the reserved credit count (0 only when `tenant_id` is None or `credits <= 0`).
    Raises `InsufficientCreditsError` if the tenant's balance cannot cover `credits`.
    """
    if tenant_id is None or credits <= 0:
        return 0
    plan_tier = await lock_tenant_ledger(db, tenant_id) or "free"
    await ensure_monthly_starter_credits(
        db,
        tenant_id=tenant_id,
        plan_tier=plan_tier,
        starter_credits=starter_credits,
    )
    mut = await reserve_credits(
        db,
        tenant_id=tenant_id,
        credits=credits,
        job_id=job_id,
        description=description,
    )
    if mut.applied or mut.duplicate:
        return int(credits)
    return 0


async def ensure_monthly_starter_credits(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    plan_tier: str,
    starter_credits: int = 100,
    period_key: str | None = None,
) -> LedgerMutationResult | None:
    """Grant starter GPU credits exactly once for a brand-new tenant with an empty ledger."""
    if starter_credits <= 0:
        return None
    if (plan_tier or "free").strip().lower() != "free":
        return None
    await set_tenant_local(db, tenant_id)
    existing = await db.execute(
        text(
            """
            SELECT balance_after
            FROM credit_ledger
            WHERE tenant_id = :tid
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """
        ),
        {"tid": str(tenant_id)},
    )
    if existing.fetchone() is not None:
        return None
    key = period_key or f"starter:{tenant_id}"
    return await grant_credits(
        db,
        tenant_id=tenant_id,
        credits=starter_credits,
        idempotency_key=f"grant:{key}",
        entry_type="grant",
        description="Free tier starter GPU credits",
        metadata={"plan_tier": "free", "starter": True},
    )


async def list_ledger_entries(
    db: AsyncSession,
    *,
    tenant_id: str | uuid.UUID,
    limit: int = 25,
) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit), 100))
    await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            SELECT id, entry_type, delta_credits, balance_after, idempotency_key,
                   ref_job_id, description, created_at
            FROM credit_ledger
            WHERE tenant_id = :tid
            ORDER BY created_at DESC, id DESC
            LIMIT :lim
            """
        ),
        {"tid": str(tenant_id), "lim": capped},
    )
    rows = res.fetchall()
    items: list[dict[str, Any]] = []
    for r in rows:
        created = getattr(r, "created_at", None)
        items.append(
            {
                "id": str(r.id),
                "entry_type": str(r.entry_type),
                "delta_credits": int(r.delta_credits),
                "balance_after": int(r.balance_after),
                "idempotency_key": str(r.idempotency_key),
                "ref_job_id": getattr(r, "ref_job_id", None),
                "description": str(getattr(r, "description", "") or ""),
                "created_at": created.isoformat() if hasattr(created, "isoformat") else None,
            }
        )
    return items
