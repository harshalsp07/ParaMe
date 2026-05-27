"""Monthly provider budget guard and idempotent usage ledger accounting."""

from __future__ import annotations

import logging
import math
import os
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

DEFAULT_MODAL_BUDGET_CENTS = 2500.0
WARNING_THRESHOLD = 0.75
BLOCK_THRESHOLD = 0.90


def _current_month_start() -> date:
    now = datetime.now(timezone.utc)
    return date(now.year, now.month, 1)


def _validate_non_negative_finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number")
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return num


def _budget_cap_cents() -> float:
    raw = os.environ.get("MODAL_BUDGET_CENTS", "").strip()
    if not raw:
        return DEFAULT_MODAL_BUDGET_CENTS
    try:
        cap = float(raw)
    except ValueError as exc:
        raise ValueError("MODAL_BUDGET_CENTS must be a finite non-negative number") from exc
    if not math.isfinite(cap) or cap < 0.0:
        raise ValueError("MODAL_BUDGET_CENTS must be a finite non-negative number")
    return cap


async def monthly_spend_cents(db: AsyncSession, provider: str = "modal") -> float:
    """Return total recorded spend in cents for the current UTC month."""
    result = await db.execute(
        text(
            """
            SELECT COALESCE(SUM(est_cost_cents), 0) AS total_cents
            FROM usage_ledger
            WHERE provider = :provider
              AND month = :month
            """
        ),
        {
            "provider": provider,
            "month": _current_month_start(),
        },
    )
    row = result.fetchone()
    if row is None or row.total_cents is None:
        return 0.0
    return float(row.total_cents)


async def allow(
    db: AsyncSession,
    provider: str,
    est_cost_cents: float,
) -> tuple[bool, float]:
    """Check whether projected monthly spend stays within 90% of the budget cap."""
    est = _validate_non_negative_finite(est_cost_cents, "est_cost_cents")
    cap = _budget_cap_cents()
    spent = await monthly_spend_cents(db, provider=provider)

    if cap <= 0.0:
        logger.warning(
            "Budget cap is zero for provider=%s; blocking request (spent=%.2f, est=%.2f)",
            provider,
            spent,
            est,
        )
        return False, 100.0

    projected = spent + est
    pct = (projected / cap) * 100.0
    allowed = projected <= (cap * BLOCK_THRESHOLD)

    if projected >= (cap * WARNING_THRESHOLD):
        logger.warning(
            "Budget usage for provider=%s reached %.1f%% of %.0f cents cap "
            "(spent=%.2f, est=%.2f, allowed=%s)",
            provider,
            pct,
            cap,
            spent,
            est,
            allowed,
        )

    return allowed, pct


async def record(
    db: AsyncSession,
    provider: str,
    units: float,
    est_cost_cents: float,
    job_id: str | uuid.UUID | None = None,
    *,
    commit: bool = True,
) -> None:
    """Record usage in usage_ledger idempotently per (provider, job_id)."""
    clean_units = _validate_non_negative_finite(units, "units")
    clean_cost = _validate_non_negative_finite(est_cost_cents, "est_cost_cents")

    parsed_job_id: uuid.UUID | None = None
    if job_id is not None:
        parsed_job_id = job_id if isinstance(job_id, uuid.UUID) else uuid.UUID(str(job_id))
        existing = await db.execute(
            text(
                """
                SELECT 1 AS exists
                FROM usage_ledger
                WHERE provider = :provider
                  AND job_id = :job_id
                LIMIT 1
                """
            ),
            {
                "provider": provider,
                "job_id": parsed_job_id,
            },
        )
        if existing.fetchone() is not None:
            return

    await db.execute(
        text(
            """
            INSERT INTO usage_ledger (provider, job_id, units, est_cost_cents, month)
            VALUES (:provider, :job_id, :units, :est_cost_cents, :month)
            """
        ),
        {
            "provider": provider,
            "job_id": parsed_job_id,
            "units": clean_units,
            "est_cost_cents": clean_cost,
            "month": _current_month_start(),
        },
    )
    if commit:
        await db.commit()
