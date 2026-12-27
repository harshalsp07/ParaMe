"""Provider-agnostic billing, subscriptions, double-entry GPU credits & idempotent webhooks."""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user
from services.billing_dodo import create_checkout_session, unwrap_dodo_webhook
from services.redis_cache import shared_redis
from services.billing_providers import (
    BillingCycle,
    BillingProviderError,
    CREDIT_PACKS,
    NormalizedBillingEvent,
    PLANS,
    WebhookVerificationError,
    get_billing_provider,
    get_entitlements,
    normalize_plan_tier,
    serialize_catalog,
    validate_return_url,
)
from services.credits import (
    ensure_monthly_starter_credits,
    get_credit_balance,
    grant_credits,
    list_ledger_entries,
)

router = APIRouter(prefix="/api/billing", tags=["Billing"])

_ALLOWED_PLAN_TIERS = frozenset({"free", "pro", "creator_pro", "studio", "team"})
_ACTIVATE_EVENTS = frozenset({"subscription.active", "subscription.renewed", "subscription.plan_changed"})
_DOWNGRADE_EVENTS = frozenset(
    {"subscription.cancelled", "subscription.expired", "subscription.failed", "subscription.paused"}
)


class CheckoutRequest(BaseModel):
    provider: Literal["razorpay", "stripe", "sandbox", "dodo"] = "dodo"
    kind: Literal["subscription", "credit_pack"] = "subscription"
    plan_id: Literal["creator_pro", "studio"] | None = None
    pack_id: str | None = None
    billing_cycle: BillingCycle = "monthly"
    product_id: str | None = None
    return_url: str | None = None


class CancelRequest(BaseModel):
    immediate: bool = False


async def _ensure_tenant(db: AsyncSession, owner_user_id: str, plan_tier: str | None = None) -> tuple[str, str]:
    res = await db.execute(
        text(
            """
            SELECT id, plan_tier
            FROM tenants
            WHERE owner_user_id = :owner_user_id
            LIMIT 1
            """
        ),
        {"owner_user_id": owner_user_id},
    )
    row = res.fetchone()
    if row is not None:
        return str(row.id), str(getattr(row, "plan_tier", "free") or "free")

    tier = plan_tier or "free"
    ins = await db.execute(
        text(
            """
            INSERT INTO tenants (owner_user_id, plan_tier)
            VALUES (:owner_user_id, :plan_tier)
            ON CONFLICT (owner_user_id) DO UPDATE SET updated_at = NOW()
            RETURNING id, plan_tier
            """
        ),
        {"owner_user_id": owner_user_id, "plan_tier": tier},
    )
    created = ins.fetchone()
    if created is None:
        raise HTTPException(status_code=500, detail="Failed to resolve tenant")
    return str(created.id), str(getattr(created, "plan_tier", tier) or tier)


async def _apply_normalized_event(
    db: AsyncSession,
    event: NormalizedBillingEvent,
) -> dict[str, Any]:
    """Persist event idempotently in payment_events and update subscription + credit ledger."""
    # Look up tenant id when owner_user_id is available.
    tenant_id: str | None = None
    if event.owner_user_id:
        tenant_id, _ = await _ensure_tenant(db, event.owner_user_id)
        await set_tenant_local(db, tenant_id)
    elif event.customer_id:
        res_t = await db.execute(
            text(
                """
                SELECT tenant_id FROM subscriptions
                WHERE provider = :provider AND provider_customer_id = :cid
                LIMIT 1
                """
            ),
            {"provider": event.provider, "cid": event.customer_id},
        )
        trow = res_t.fetchone()
        if trow is not None:
            tenant_id = str(trow.tenant_id)
            await set_tenant_local(db, tenant_id)

    ins = await db.execute(
        text(
            """
            INSERT INTO payment_events (
                provider, event_id, event_type, tenant_id, amount_cents, currency, status, payload_sha256
            )
            VALUES (
                :provider, :event_id, :event_type, :tenant_id, :amount_cents, :currency, 'processed', :payload_sha256
            )
            ON CONFLICT (provider, event_id) DO NOTHING
            RETURNING event_id
            """
        ),
        {
            "provider": event.provider,
            "event_id": event.event_id,
            "event_type": event.event_type,
            "tenant_id": tenant_id,
            "amount_cents": event.amount_cents,
            "currency": event.currency,
            "payload_sha256": event.payload_sha256,
        },
    )
    if ins.fetchone() is None:
        await db.commit()
        return {"received": True, "duplicate": True, "applied": False, "credits_granted": 0}

    applied = False
    credits_granted = 0

    if tenant_id is not None and event.action == "activate_plan" and event.plan_tier is not None:
        await db.execute(
            text(
                """
                UPDATE tenants
                SET plan_tier = :plan_tier, updated_at = NOW()
                WHERE id = :tid
                """
            ),
            {"plan_tier": event.plan_tier, "tid": tenant_id},
        )
        await db.execute(
            text(
                """
                INSERT INTO subscriptions (
                    tenant_id, owner_user_id, provider, provider_subscription_id,
                    provider_customer_id, plan_tier, billing_cycle, currency,
                    amount_cents, status, cancel_at_period_end, current_period_start
                )
                VALUES (
                    :tid, :owner, :provider, :sub_id,
                    :cust_id, :plan_tier, :cycle, :currency,
                    :amount_cents, 'active', FALSE, NOW()
                )
                ON CONFLICT (tenant_id) DO UPDATE
                SET provider = EXCLUDED.provider,
                    provider_subscription_id = COALESCE(EXCLUDED.provider_subscription_id, subscriptions.provider_subscription_id),
                    provider_customer_id = COALESCE(EXCLUDED.provider_customer_id, subscriptions.provider_customer_id),
                    plan_tier = EXCLUDED.plan_tier,
                    billing_cycle = EXCLUDED.billing_cycle,
                    currency = EXCLUDED.currency,
                    amount_cents = EXCLUDED.amount_cents,
                    status = 'active',
                    cancel_at_period_end = FALSE,
                    updated_at = NOW()
                """
            ),
            {
                "tid": tenant_id,
                "owner": event.owner_user_id or "unknown",
                "provider": event.provider,
                "sub_id": event.subscription_id,
                "cust_id": event.customer_id,
                "plan_tier": event.plan_tier,
                "cycle": event.billing_cycle,
                "currency": event.currency,
                "amount_cents": event.amount_cents,
            },
        )
        if event.credits_to_grant > 0:
            mut = await grant_credits(
                db,
                tenant_id=tenant_id,
                credits=event.credits_to_grant,
                idempotency_key=f"billing:{event.provider}:{event.event_id}",
                entry_type="grant",
                description=f"{PLANS[event.plan_tier].name} monthly credit grant",
                metadata={"provider": event.provider, "plan_tier": event.plan_tier},
            )
            credits_granted = event.credits_to_grant if mut.applied else 0
        applied = True

    elif tenant_id is not None and event.action == "grant_credits" and event.credits_to_grant > 0:
        mut = await grant_credits(
            db,
            tenant_id=tenant_id,
            credits=event.credits_to_grant,
            idempotency_key=f"pack:{event.provider}:{event.event_id}",
            entry_type="purchase",
            description=f"Credit pack purchase (+{event.credits_to_grant} credits)",
            metadata={"provider": event.provider, "amount_cents": event.amount_cents, "currency": event.currency},
        )
        credits_granted = event.credits_to_grant if mut.applied else 0
        applied = True

    elif tenant_id is not None and event.action == "downgrade_free":
        # Graceful downgrade: plan reverts to free; NEVER delete scans, looks, or memories.
        await db.execute(
            text(
                """
                UPDATE tenants
                SET plan_tier = 'free', updated_at = NOW()
                WHERE id = :tid
                """
            ),
            {"tid": tenant_id},
        )
        await db.execute(
            text(
                """
                UPDATE subscriptions
                SET plan_tier = 'free', status = 'cancelled', updated_at = NOW()
                WHERE tenant_id = :tid
                """
            ),
            {"tid": tenant_id},
        )
        applied = True

    await db.commit()
    return {
        "received": True,
        "duplicate": False,
        "applied": applied,
        "credits_granted": credits_granted,
        "provider": event.provider,
        "action": event.action,
    }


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


@router.get("/plans")
async def list_billing_plans():
    """Return Free / Creator Pro / Studio plans, PAYG credit packs, credit costs, and configured providers."""
    return serialize_catalog()


@router.get("/summary")
async def get_billing_summary(
    ledger_limit: int = Query(default=20, ge=1, le=100),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return active plan, entitlements, live credit balance, recent invoices, and ledger history."""
    tenant_id, raw_tier = await _ensure_tenant(db, user.sub)
    await set_tenant_local(db, tenant_id)
    plan_tier = normalize_plan_tier(raw_tier)
    entitlements = get_entitlements(plan_tier)

    starter = await ensure_monthly_starter_credits(
        db,
        tenant_id=tenant_id,
        plan_tier=plan_tier,
        starter_credits=PLANS["free"].monthly_credits,
    )
    if starter is not None and starter.applied:
        await db.commit()

    sub_row = (
        await db.execute(
            text(
                """
                SELECT provider, status, billing_cycle, currency, amount_cents,
                       cancel_at_period_end, current_period_end, updated_at
                FROM subscriptions
                WHERE tenant_id = :tid
                LIMIT 1
                """
            ),
            {"tid": tenant_id},
        )
    ).fetchone()

    credit_balance = await get_credit_balance(db, tenant_id)
    ledger = await list_ledger_entries(db, tenant_id=tenant_id, limit=ledger_limit)

    invoices_res = await db.execute(
        text(
            """
            SELECT provider, event_id, event_type, amount_cents, currency, status, received_at
            FROM payment_events
            WHERE tenant_id = :tid
            ORDER BY received_at DESC
            LIMIT 25
            """
        ),
        {"tid": tenant_id},
    )
    invoices = []
    for r in invoices_res.fetchall():
        ts = getattr(r, "received_at", None)
        invoices.append(
            {
                "provider": str(r.provider),
                "event_id": str(r.event_id),
                "event_type": str(r.event_type),
                "amount_cents": int(r.amount_cents or 0),
                "currency": str(r.currency or "USD"),
                "status": str(r.status or "processed"),
                "received_at": ts.isoformat() if hasattr(ts, "isoformat") else None,
            }
        )

    subscription = None
    if sub_row is not None:
        cpe = getattr(sub_row, "current_period_end", None)
        subscription = {
            "provider": str(sub_row.provider),
            "status": str(sub_row.status),
            "billing_cycle": str(sub_row.billing_cycle),
            "currency": str(sub_row.currency),
            "amount_cents": int(sub_row.amount_cents or 0),
            "cancel_at_period_end": bool(sub_row.cancel_at_period_end),
            "current_period_end": cpe.isoformat() if hasattr(cpe, "isoformat") else None,
        }

    api_keys_count = len(
        (
            await db.execute(
                text(
                    """
                    SELECT id FROM api_keys
                    WHERE owner_user_id = :owner
                      AND revoked_at IS NULL
                      AND (expires_at IS NULL OR expires_at > NOW())
                    """
                ),
                {"owner": user.sub},
            )
        ).fetchall()
    )

    return {
        "plan_tier": plan_tier,
        "entitlements": entitlements,
        "usage": {
            "active_api_keys": api_keys_count,
            "max_api_keys": entitlements["max_api_keys"],
        },
        "credit_balance": credit_balance,
        "subscription": subscription,
        "invoices": invoices,
        "ledger": ledger,
        "graceful_downgrade_guarantee": "Downgrading never deletes your scans, closet looks, voices, or memories.",
    }


_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


@router.post("/checkout")
async def start_checkout(
    req: CheckoutRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: ClerkUser = Depends(require_clerk_user),
):
    try:
        safe_return = validate_return_url(req.return_url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    item_for_key = req.pack_id if req.kind == "credit_pack" else (req.plan_id or "creator_pro")
    cache_key: str | None = None
    if idempotency_key is not None and idempotency_key.strip():
        clean_ikey = idempotency_key.strip()
        if not _IDEMPOTENCY_KEY_RE.fullmatch(clean_ikey):
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key must be 8-128 chars matching [A-Za-z0-9_-].",
            )
        scope_hash = hashlib.sha256(
            f"{user.sub}|{req.provider}|{req.kind}|{item_for_key}|{req.billing_cycle}|{clean_ikey}".encode("utf-8")
        ).hexdigest()[:32]
        cache_key = f"checkout:idem:{scope_hash}"
        cached = await shared_redis.get_json(cache_key)
        if isinstance(cached, dict) and cached.get("checkout_url"):
            return cached

    if req.provider == "dodo":
        product_id = (req.product_id or os.environ.get("DODO_PRO_PRODUCT_ID", "")).strip()
        if not product_id:
            raise HTTPException(status_code=503, detail="Billing product is not configured")
        if not os.environ.get("DODO_PAYMENTS_API_KEY", "").strip():
            raise HTTPException(status_code=503, detail="Dodo Payments is not configured")
        resp = await create_checkout_session(
            product_id=product_id,
            customer_email=user.email,
            return_url=safe_return,
            metadata={"clerk_user_id": user.sub, "plan_tier": req.plan_id or "pro"},
        )
        if cache_key and isinstance(resp, dict) and resp.get("checkout_url"):
            await shared_redis.set_json(cache_key, resp, ttl_s=600)
        return resp

    item_id = req.pack_id if req.kind == "credit_pack" else (req.plan_id or "creator_pro")
    if not item_id:
        raise HTTPException(status_code=422, detail="pack_id or plan_id is required")
    if req.kind == "credit_pack" and item_id not in CREDIT_PACKS:
        raise HTTPException(status_code=422, detail="Unknown credit pack id")

    try:
        provider = get_billing_provider(req.provider)
        result = await provider.create_checkout(
            owner_user_id=user.sub,
            customer_email=user.email,
            kind=req.kind,
            item_id=item_id,
            billing_cycle=req.billing_cycle,
            return_url=safe_return,
        )
    except BillingProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    payload = {
        "provider": result.provider,
        "session_id": result.session_id,
        "checkout_url": result.checkout_url,
        "amount": result.amount,
        "currency": result.currency,
        "kind": result.kind,
        "item_id": result.item_id,
        "mode": result.mode,
        "extra": result.extra,
    }
    if cache_key and payload.get("checkout_url"):
        await shared_redis.set_json(cache_key, payload, ttl_s=600)
    return payload


@router.post("/cancel")
async def cancel_subscription(
    req: CancelRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel subscription gracefully without deleting any user scans, looks, or memories."""
    tenant_id, _tier = await _ensure_tenant(db, user.sub)
    await set_tenant_local(db, tenant_id)
    if req.immediate:
        await db.execute(
            text("UPDATE tenants SET plan_tier = 'free', updated_at = NOW() WHERE id = :tid"),
            {"tid": tenant_id},
        )
        await db.execute(
            text("UPDATE subscriptions SET plan_tier = 'free', status = 'cancelled', cancel_at_period_end = TRUE, updated_at = NOW() WHERE tenant_id = :tid"),
            {"tid": tenant_id},
        )
        await db.commit()
        return {"status": "cancelled", "plan_tier": "free", "data_deleted": False}

    await db.execute(
        text("UPDATE subscriptions SET cancel_at_period_end = TRUE, updated_at = NOW() WHERE tenant_id = :tid"),
        {"tid": tenant_id},
    )
    await db.commit()
    return {"status": "scheduled_cancellation", "cancel_at_period_end": True, "data_deleted": False}


@router.get("/downgrade-preview")
async def downgrade_preview(
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Reassure the creator exactly what stays intact when reverting to Free."""
    tenant_id, raw_tier = await _ensure_tenant(db, user.sub)
    credit_balance = await get_credit_balance(db, tenant_id)
    return {
        "current_plan": normalize_plan_tier(raw_tier),
        "target_plan": "free",
        "preserved_data": [
            "All offline APK scans, Talking Buddy streaks & mini-game scores",
            "All existing cloud avatar looks & C2PA provenance manifests",
            "All Memory Vault items & conversation history",
            f"All purchased GPU credits remaining ({credit_balance} credits)",
        ],
        "changes": [
            "New cloud GPU builds use starter queue instead of priority L4 queue",
            "Embeds display the subtle ParaMe attribution badge",
            "Monthly credit grant adjusts to Free starter quota (100/mo)",
        ],
    }


@router.post("/webhooks/razorpay")
async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    raw_body = await request.body()
    try:
        provider = get_billing_provider("razorpay")
        event = provider.verify_and_parse_webhook(raw_body, dict(request.headers))
    except BillingProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except WebhookVerificationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _apply_normalized_event(db, event)


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    raw_body = await request.body()
    try:
        provider = get_billing_provider("stripe")
        event = provider.verify_and_parse_webhook(raw_body, dict(request.headers))
    except BillingProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except WebhookVerificationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _apply_normalized_event(db, event)


@router.post("/webhooks/sandbox")
async def sandbox_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    raw_body = await request.body()
    try:
        provider = get_billing_provider("sandbox")
        event = provider.verify_and_parse_webhook(raw_body, dict(request.headers))
    except BillingProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except WebhookVerificationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _apply_normalized_event(db, event)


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
        resolved_tid: str | None = None
        if plan_tier is not None and owner_user_id is not None:
            t_res = await db.execute(
                text(
                    """
                    INSERT INTO tenants (owner_user_id, plan_tier, dodo_customer_id)
                    VALUES (:owner_user_id, :plan_tier, :customer_id)
                    ON CONFLICT (owner_user_id) DO UPDATE
                    SET plan_tier = EXCLUDED.plan_tier,
                        dodo_customer_id = COALESCE(EXCLUDED.dodo_customer_id, tenants.dodo_customer_id),
                        updated_at = NOW()
                    RETURNING id
                    """
                ),
                {
                    "owner_user_id": owner_user_id,
                    "plan_tier": plan_tier,
                    "customer_id": customer_id,
                },
            )
            t_row = t_res.fetchone()
            resolved_tid = str(t_row.id) if t_row is not None and getattr(t_row, "id", None) else None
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
            upd_row = upd.fetchone()
            if upd_row is not None:
                resolved_tid = str(upd_row.id) if getattr(upd_row, "id", None) else None
                plan_updated = True

        # Mirror verified Dodo webhook into unified payment_events, subscriptions & credit_ledger.
        import hashlib

        payload_sha256 = hashlib.sha256(raw_body).hexdigest()
        data_obj = event.get("data") if isinstance(event.get("data"), dict) else {}
        raw_amount = data_obj.get("total_amount") or data_obj.get("amount_cents") or 0
        try:
            amount_cents = int(raw_amount)
        except (TypeError, ValueError):
            amount_cents = 0
        currency = str(data_obj.get("currency") or "USD").upper()[:8]
        await db.execute(
            text(
                """
                INSERT INTO payment_events (
                    provider, event_id, event_type, tenant_id, amount_cents, currency, status, payload_sha256
                )
                VALUES (
                    'dodo', :event_id, :event_type, :tenant_id, :amount_cents, :currency, 'processed', :payload_sha256
                )
                ON CONFLICT (provider, event_id) DO NOTHING
                """
            ),
            {
                "event_id": event_id,
                "event_type": event_type,
                "tenant_id": resolved_tid,
                "amount_cents": amount_cents,
                "currency": currency,
                "payload_sha256": payload_sha256,
            },
        )
        if resolved_tid is not None and plan_tier is not None:
            await set_tenant_local(db, resolved_tid)
            norm_tier = normalize_plan_tier(plan_tier)
            if event_type in _ACTIVATE_EVENTS:
                await db.execute(
                    text(
                        """
                        INSERT INTO subscriptions (
                            tenant_id, owner_user_id, provider, provider_subscription_id,
                            provider_customer_id, plan_tier, billing_cycle, currency,
                            amount_cents, status, cancel_at_period_end, current_period_start
                        )
                        VALUES (
                            :tid, :owner, 'dodo', :sub_id,
                            :cust_id, :plan_tier, 'monthly', :currency,
                            :amount_cents, 'active', FALSE, NOW()
                        )
                        ON CONFLICT (tenant_id) DO UPDATE
                        SET provider = 'dodo',
                            provider_subscription_id = COALESCE(EXCLUDED.provider_subscription_id, subscriptions.provider_subscription_id),
                            provider_customer_id = COALESCE(EXCLUDED.provider_customer_id, subscriptions.provider_customer_id),
                            plan_tier = EXCLUDED.plan_tier,
                            currency = EXCLUDED.currency,
                            amount_cents = EXCLUDED.amount_cents,
                            status = 'active',
                            cancel_at_period_end = FALSE,
                            updated_at = NOW()
                        """
                    ),
                    {
                        "tid": resolved_tid,
                        "owner": owner_user_id or "unknown",
                        "sub_id": str(data_obj.get("subscription_id") or "") or None,
                        "cust_id": customer_id,
                        "plan_tier": norm_tier,
                        "currency": currency,
                        "amount_cents": amount_cents,
                    },
                )
                credits_to_grant = PLANS[norm_tier].monthly_credits
                if credits_to_grant > 0:
                    await grant_credits(
                        db,
                        tenant_id=resolved_tid,
                        credits=credits_to_grant,
                        idempotency_key=f"billing:dodo:{event_id}",
                        entry_type="grant",
                        description=f"{PLANS[norm_tier].name} monthly credit grant (Dodo)",
                        metadata={"provider": "dodo", "plan_tier": norm_tier},
                    )
            elif event_type in _DOWNGRADE_EVENTS:
                await db.execute(
                    text(
                        """
                        UPDATE subscriptions
                        SET plan_tier = 'free', status = 'cancelled', updated_at = NOW()
                        WHERE tenant_id = :tid
                        """
                    ),
                    {"tid": resolved_tid},
                )

    await db.commit()
    return {"received": True, "duplicate": inserted is None, "plan_updated": plan_updated}
