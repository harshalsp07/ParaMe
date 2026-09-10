"""Dodo Payments checkout & raw-bytes idempotent webhook routes."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user
from services.billing_dodo import create_checkout_session, unwrap_dodo_webhook

router = APIRouter(prefix="/api/billing", tags=["Billing"])

_ALLOWED_PLAN_TIERS = frozenset({"free", "pro", "team"})
_ACTIVATE_EVENTS = frozenset({"subscription.active", "subscription.renewed", "subscription.plan_changed"})
_DOWNGRADE_EVENTS = frozenset(
    {"subscription.cancelled", "subscription.expired", "subscription.failed", "subscription.paused"}
)


class CheckoutRequest(BaseModel):
    product_id: str | None = None
    return_url: str | None = None


def _resolve_plan_update(event: dict[str, Any], event_type: str) -> tuple[str | None, str | None, str | None]:
    """Extract (owner_user_id, dodo_customer_id, plan_tier) from a verified Dodo event."""
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}

    owner_user_id = str(
        metadata.get("clerk_user_id")
        or metadata.get("owner_user_id")
        or ""
    ).strip() or None
    customer_id = str(
        data.get("customer_id")
        or customer.get("customer_id")
        or ""
    ).strip() or None

    raw_tier = str(metadata.get("plan_tier") or "").strip().lower()
    if event_type in _ACTIVATE_EVENTS:
        plan_tier = raw_tier if raw_tier in _ALLOWED_PLAN_TIERS else "pro"
    elif event_type in _DOWNGRADE_EVENTS:
        plan_tier = "free"
    else:
        plan_tier = None

    return owner_user_id, customer_id, plan_tier


@router.post("/checkout")
async def start_checkout(
    req: CheckoutRequest,
    user: ClerkUser = Depends(require_clerk_user),
):
    product_id = (req.product_id or os.environ.get("DODO_PRO_PRODUCT_ID", "")).strip()
    if not product_id:
        raise HTTPException(status_code=503, detail="Billing product is not configured")
    if not os.environ.get("DODO_PAYMENTS_API_KEY", "").strip():
        raise HTTPException(status_code=503, detail="Dodo Payments is not configured")
    return await create_checkout_session(
        product_id=product_id,
        customer_email=user.email,
        return_url=req.return_url,
        metadata={"clerk_user_id": user.sub, "plan_tier": "pro"},
    )


@router.post("/webhooks/dodo")
async def dodo_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not os.environ.get("DODO_PAYMENTS_WEBHOOK_KEY", "").strip():
        raise HTTPException(status_code=503, detail="Dodo webhook key is not configured")
    raw_body = await request.body()
    headers = dict(request.headers)
    try:
        event = unwrap_dodo_webhook(raw_body, headers)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook signature") from exc

    event_id = str(event.get("event_id") or headers.get("webhook-id") or "")
    event_type = str(event.get("type") or "unknown")
    if not event_id:
        raise HTTPException(status_code=400, detail="Missing webhook event_id")

    res = await db.execute(
        text(
            """
            INSERT INTO billing_webhook_events (event_id, event_type)
            VALUES (:event_id, :event_type)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING event_id
            """
        ),
        {"event_id": event_id, "event_type": event_type},
    )
    inserted = res.fetchone()
    plan_updated = False

    if inserted is not None:
        owner_user_id, customer_id, plan_tier = _resolve_plan_update(event, event_type)
        if plan_tier is not None and owner_user_id is not None:
            await db.execute(
                text(
                    """
                    INSERT INTO tenants (owner_user_id, plan_tier, dodo_customer_id)
                    VALUES (:owner_user_id, :plan_tier, :customer_id)
                    ON CONFLICT (owner_user_id) DO UPDATE
                    SET plan_tier = EXCLUDED.plan_tier,
                        dodo_customer_id = COALESCE(EXCLUDED.dodo_customer_id, tenants.dodo_customer_id),
                        updated_at = NOW()
                    """
                ),
                {
                    "owner_user_id": owner_user_id,
                    "plan_tier": plan_tier,
                    "customer_id": customer_id,
                },
            )
            plan_updated = True
        elif plan_tier is not None and customer_id is not None:
            upd = await db.execute(
                text(
                    """
                    UPDATE tenants
                    SET plan_tier = :plan_tier,
                        updated_at = NOW()
                    WHERE dodo_customer_id = :customer_id
                    RETURNING id
                    """
                ),
                {"plan_tier": plan_tier, "customer_id": customer_id},
            )
            plan_updated = upd.fetchone() is not None

    await db.commit()
    return {"received": True, "duplicate": inserted is None, "plan_updated": plan_updated}
