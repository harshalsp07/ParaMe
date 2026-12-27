"""Provider-agnostic billing engine: Razorpay (IN/UPI/INR), Stripe (Global/USD), and Sandbox."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

import httpx

BillingProviderName = Literal["razorpay", "stripe", "sandbox", "dodo"]
PlanId = Literal["free", "creator_pro", "studio"]
BillingCycle = Literal["monthly", "annual"]

STRIPE_WEBHOOK_TOLERANCE_S = 300


@dataclass(frozen=True)
class PlanSpec:
    id: PlanId
    name: str
    tagline: str
    monthly_usd_cents: int
    annual_usd_cents: int
    monthly_inr_paise: int
    annual_inr_paise: int
    monthly_credits: int
    max_looks: int
    max_custom_rooms: int
    max_api_keys: int
    max_memory_items: int
    voice_fidelity: str
    priority_gpu_queue: bool
    remove_watermark: bool
    features: tuple[str, ...]


@dataclass(frozen=True)
class CreditPackSpec:
    id: str
    name: str
    credits: int
    usd_cents: int
    inr_paise: int
    badge: str | None = None


PLANS: dict[str, PlanSpec] = {
    "free": PlanSpec(
        id="free",
        name="Free",
        tagline="Full offline Android APK + 1 starter cloud twin forever.",
        monthly_usd_cents=0,
        annual_usd_cents=0,
        monthly_inr_paise=0,
        annual_inr_paise=0,
        monthly_credits=100,
        max_looks=3,
        max_custom_rooms=1,
        max_api_keys=1,
        max_memory_items=150,
        voice_fidelity="starter",
        priority_gpu_queue=False,
        remove_watermark=False,
        features=(
            "Full offline Android APK (scanning, games, Talking Buddy, stickers, Live Link, HTML postcard)",
            "1 public /u/[handle] cloud twin with starter AI chat",
            "100 starter GPU credits / month",
            "Basic zero-shot voice preview & C2PA capture manifest",
        ),
    ),
    "creator_pro": PlanSpec(
        id="creator_pro",
        name="Creator Pro",
        tagline="Relightable cloud avatars, cloned voice, expanded memory, no watermark.",
        monthly_usd_cents=1900,
        annual_usd_cents=18000,
        monthly_inr_paise=149900,
        annual_inr_paise=1439000,
        monthly_credits=1500,
        max_looks=100,
        max_custom_rooms=20,
        max_api_keys=5,
        max_memory_items=5000,
        voice_fidelity="studio_hd",
        priority_gpu_queue=True,
        remove_watermark=True,
        features=(
            "Relightable HRAvatar & FlashAvatar cloud Modal L4 builds",
            "Unlimited Digital Twin Closet Looks & rollback history",
            "Studio-HD voice cloning with AudioSeal watermarking",
            "5,000 Memory Vault entries + custom .sog/.spz room backdrops",
            "Priority L4 GPU queue & watermark-free embeds",
        ),
    ),
    "studio": PlanSpec(
        id="studio",
        name="Studio / Developer",
        tagline="High-throughput API embeds, team workflows, bulk renders & commercial tools.",
        monthly_usd_cents=5900,
        annual_usd_cents=56400,
        monthly_inr_paise=479900,
        annual_inr_paise=4599000,
        monthly_credits=6000,
        max_looks=500,
        max_custom_rooms=100,
        max_api_keys=25,
        max_memory_items=50000,
        voice_fidelity="studio_hd",
        priority_gpu_queue=True,
        remove_watermark=True,
        features=(
            "6,000 GPU credits / month for bulk avatar & voice renders",
            "25 scoped developer API keys & custom embed origins",
            "Commercial Live Link Face & Creator Pack workflows",
            "50,000 Memory Vault entries & multi-persona support",
        ),
    ),
}

CREDIT_PACKS: dict[str, CreditPackSpec] = {
    "pack_500": CreditPackSpec(
        id="pack_500",
        name="500 GPU Credits",
        credits=500,
        usd_cents=600,
        inr_paise=49900,
    ),
    "pack_2000": CreditPackSpec(
        id="pack_2000",
        name="2,000 GPU Credits",
        credits=2000,
        usd_cents=1900,
        inr_paise=159900,
        badge="Popular",
    ),
    "pack_6000": CreditPackSpec(
        id="pack_6000",
        name="6,000 GPU Credits",
        credits=6000,
        usd_cents=4900,
        inr_paise=399900,
        badge="Best value",
    ),
}

# Credit costs for GPU-backed operations (transparent & deterministic).
CREDIT_COSTS: dict[str, int] = {
    "avatar_single_lam": 40,
    "avatar_hravatar_relight": 180,
    "avatar_full_body_lhm": 90,
    "asset_trellis_3d": 25,
    "room_sharp_3dgs": 10,
    "room_one2scene_360": 50,
    "voice_expressive_pack": 20,
    "voice_train_hd": 150,
    "song_generate": 35,
}


def normalize_plan_tier(raw: str | None) -> PlanId:
    value = (raw or "").strip().lower()
    if value in ("creator_pro", "pro"):
        return "creator_pro"
    if value in ("studio", "team"):
        return "studio"
    return "free"


def get_entitlements(plan_tier: str | None) -> dict[str, Any]:
    spec = PLANS[normalize_plan_tier(plan_tier)]
    return {
        "plan_tier": spec.id,
        "name": spec.name,
        "monthly_credits": spec.monthly_credits,
        "max_looks": spec.max_looks,
        "max_custom_rooms": spec.max_custom_rooms,
        "max_api_keys": spec.max_api_keys,
        "max_memory_items": spec.max_memory_items,
        "voice_fidelity": spec.voice_fidelity,
        "priority_gpu_queue": spec.priority_gpu_queue,
        "remove_watermark": spec.remove_watermark,
    }


def serialize_catalog() -> dict[str, Any]:
    return {
        "plans": [
            {
                "id": p.id,
                "name": p.name,
                "tagline": p.tagline,
                "monthly_usd_cents": p.monthly_usd_cents,
                "annual_usd_cents": p.annual_usd_cents,
                "monthly_inr_paise": p.monthly_inr_paise,
                "annual_inr_paise": p.annual_inr_paise,
                "monthly_credits": p.monthly_credits,
                "max_looks": p.max_looks,
                "max_custom_rooms": p.max_custom_rooms,
                "max_api_keys": p.max_api_keys,
                "max_memory_items": p.max_memory_items,
                "voice_fidelity": p.voice_fidelity,
                "priority_gpu_queue": p.priority_gpu_queue,
                "remove_watermark": p.remove_watermark,
                "features": list(p.features),
            }
            for p in PLANS.values()
        ],
        "credit_packs": [
            {
                "id": pk.id,
                "name": pk.name,
                "credits": pk.credits,
                "usd_cents": pk.usd_cents,
                "inr_paise": pk.inr_paise,
                "badge": pk.badge,
            }
            for pk in CREDIT_PACKS.values()
        ],
        "credit_costs": dict(CREDIT_COSTS),
        "providers": available_providers(),
    }


def is_sandbox_allowed() -> bool:
    env = os.environ.get("ENVIRONMENT", "development").strip().lower()
    if env != "production":
        return True
    return os.environ.get("ALLOW_SANDBOX_BILLING", "").strip() == "1"


def available_providers() -> list[dict[str, Any]]:
    return [
        {
            "id": "razorpay",
            "label": "Razorpay (India · UPI / Cards / NetBanking)",
            "currency": "INR",
            "configured": bool(
                os.environ.get("RAZORPAY_KEY_ID", "").strip()
                and os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
            ),
        },
        {
            "id": "stripe",
            "label": "Stripe (Global · Cards / Apple & Google Pay)",
            "currency": "USD",
            "configured": bool(os.environ.get("STRIPE_SECRET_KEY", "").strip()),
        },
        {
            "id": "dodo",
            "label": "Dodo Payments",
            "currency": "USD",
            "configured": bool(os.environ.get("DODO_PAYMENTS_API_KEY", "").strip()),
        },
        {
            "id": "sandbox",
            "label": "Local Test Sandbox",
            "currency": "USD",
            "configured": is_sandbox_allowed(),
        },
    ]


def validate_return_url(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    clean = raw.strip()
    parts = urlsplit(clean)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("return_url must be a valid http or https URL")
    return clean


@dataclass(frozen=True)
class NormalizedBillingEvent:
    provider: BillingProviderName
    event_id: str
    event_type: str
    owner_user_id: str | None
    customer_id: str | None
    subscription_id: str | None
    plan_tier: PlanId | None
    billing_cycle: BillingCycle
    credits_to_grant: int
    amount_cents: int
    currency: str
    action: Literal["activate_plan", "downgrade_free", "grant_credits", "cancel_at_period_end", "noop"]
    payload_sha256: str
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckoutResult:
    provider: BillingProviderName
    session_id: str
    checkout_url: str | None
    amount: int
    currency: str
    kind: Literal["subscription", "credit_pack"]
    item_id: str
    mode: Literal["live", "sandbox"]
    extra: dict[str, Any] = field(default_factory=dict)


class BillingProviderError(RuntimeError):
    """Raised when a billing provider fails or is misconfigured."""


class WebhookVerificationError(ValueError):
    """Raised when a webhook signature is missing, stale, or invalid."""


class BillingProvider(Protocol):
    name: BillingProviderName

    async def create_checkout(
        self,
        *,
        owner_user_id: str,
        customer_email: str | None,
        kind: Literal["subscription", "credit_pack"],
        item_id: str,
        billing_cycle: BillingCycle,
        return_url: str | None,
    ) -> CheckoutResult: ...

    def verify_and_parse_webhook(
        self,
        raw_body: bytes,
        headers: dict[str, str],
    ) -> NormalizedBillingEvent: ...


def _payload_hash(raw_body: bytes) -> str:
    return hashlib.sha256(raw_body).hexdigest()


def _header_ci(headers: dict[str, str], key: str) -> str:
    target = key.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return str(v).strip()
    return ""


def _hmac_hex(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def sign_sandbox_webhook(raw_body: bytes, secret: str) -> str:
    return _hmac_hex(secret, raw_body)


class SandboxBillingProvider:
    """Deterministic local/test provider matching real webhook verification & ledger semantics."""

    name: BillingProviderName = "sandbox"

    def _secret(self) -> str:
        return os.environ.get("SANDBOX_BILLING_WEBHOOK_SECRET", "").strip() or "parame-sandbox-dev-secret"

    async def create_checkout(
        self,
        *,
        owner_user_id: str,
        customer_email: str | None,
        kind: Literal["subscription", "credit_pack"],
        item_id: str,
        billing_cycle: BillingCycle,
        return_url: str | None,
    ) -> CheckoutResult:
        if not is_sandbox_allowed():
            raise BillingProviderError("Sandbox billing provider is disabled in production.")
        session_id = f"sbx_{uuid.uuid4().hex[:16]}"
        if kind == "subscription":
            plan = PLANS.get(normalize_plan_tier(item_id))
            if plan is None or plan.id == "free":
                raise BillingProviderError("Select a paid plan for subscription checkout.")
            amount = plan.annual_usd_cents if billing_cycle == "annual" else plan.monthly_usd_cents
        else:
            pack = CREDIT_PACKS.get(item_id)
            if pack is None:
                raise BillingProviderError(f"Unknown credit pack: {item_id}")
            amount = pack.usd_cents

        return CheckoutResult(
            provider="sandbox",
            session_id=session_id,
            checkout_url=return_url,
            amount=amount,
            currency="USD",
            kind=kind,
            item_id=item_id,
            mode="sandbox",
            extra={
                "owner_user_id": owner_user_id,
                "customer_email": customer_email,
                "billing_cycle": billing_cycle,
            },
        )

    def verify_and_parse_webhook(
        self,
        raw_body: bytes,
        headers: dict[str, str],
    ) -> NormalizedBillingEvent:
        if not is_sandbox_allowed():
            raise BillingProviderError("Sandbox billing webhooks are disabled in production.")
        sig = _header_ci(headers, "X-ParaMe-Sandbox-Signature")
        if not sig:
            raise WebhookVerificationError("Missing X-ParaMe-Sandbox-Signature header.")
        expected = _hmac_hex(self._secret(), raw_body)
        if not hmac.compare_digest(sig.lower(), expected.lower()):
            raise WebhookVerificationError("Invalid sandbox webhook signature.")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise WebhookVerificationError("Invalid JSON payload.") from exc

        event_id = str(payload.get("event_id") or "").strip()
        event_type = str(payload.get("event_type") or payload.get("type") or "").strip()
        if not event_id or not event_type:
            raise WebhookVerificationError("Missing event_id or event_type.")

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        owner = str(data.get("owner_user_id") or "").strip() or None
        cycle_raw = str(data.get("billing_cycle") or "monthly").lower()
        cycle: BillingCycle = "annual" if cycle_raw == "annual" else "monthly"
        amount = int(data.get("amount_cents") or 0)
        currency = str(data.get("currency") or "USD").upper()
        customer_id = str(data.get("customer_id") or "").strip() or None
        sub_id = str(data.get("subscription_id") or "").strip() or None

        if event_type in ("subscription.activated", "subscription.renewed"):
            tier = normalize_plan_tier(data.get("plan_tier"))
            credits = int(data.get("credits") or PLANS[tier].monthly_credits)
            return NormalizedBillingEvent(
                provider="sandbox",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier=tier,
                billing_cycle=cycle,
                credits_to_grant=credits,
                amount_cents=amount,
                currency=currency,
                action="activate_plan",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=data,
            )
        if event_type == "credits.purchased":
            pack_id = str(data.get("pack_id") or "")
            pack = CREDIT_PACKS.get(pack_id)
            credits = int(data.get("credits") or (pack.credits if pack else 0))
            return NormalizedBillingEvent(
                provider="sandbox",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier=None,
                billing_cycle=cycle,
                credits_to_grant=credits,
                amount_cents=amount or (pack.usd_cents if pack else 0),
                currency=currency,
                action="grant_credits",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=data,
            )
        if event_type in ("subscription.cancelled", "subscription.expired"):
            return NormalizedBillingEvent(
                provider="sandbox",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier="free",
                billing_cycle=cycle,
                credits_to_grant=0,
                amount_cents=0,
                currency=currency,
                action="downgrade_free",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=data,
            )
        return NormalizedBillingEvent(
            provider="sandbox",
            event_id=event_id,
            event_type=event_type,
            owner_user_id=owner,
            customer_id=customer_id,
            subscription_id=sub_id,
            plan_tier=None,
            billing_cycle=cycle,
            credits_to_grant=0,
            amount_cents=amount,
            currency=currency,
            action="noop",
            payload_sha256=_payload_hash(raw_body),
            raw_metadata=data,
        )


class RazorpayProvider:
    """Razorpay Billing Provider (India: UPI, Cards, NetBanking, INR)."""

    name: BillingProviderName = "razorpay"

    def _credentials(self) -> tuple[str, str]:
        key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
        key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
        if not key_id or not key_secret:
            raise BillingProviderError("Razorpay is not configured (set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET).")
        return key_id, key_secret

    async def create_checkout(
        self,
        *,
        owner_user_id: str,
        customer_email: str | None,
        kind: Literal["subscription", "credit_pack"],
        item_id: str,
        billing_cycle: BillingCycle,
        return_url: str | None,
    ) -> CheckoutResult:
        key_id, key_secret = self._credentials()
        if kind == "subscription":
            plan = PLANS.get(normalize_plan_tier(item_id))
            if plan is None or plan.id == "free":
                raise BillingProviderError("Select a paid plan for Razorpay checkout.")
            amount_paise = plan.annual_inr_paise if billing_cycle == "annual" else plan.monthly_inr_paise
            notes = {
                "owner_user_id": owner_user_id,
                "kind": "subscription",
                "plan_tier": plan.id,
                "billing_cycle": billing_cycle,
            }
            desc = f"ParaMe {plan.name} ({billing_cycle})"
        else:
            pack = CREDIT_PACKS.get(item_id)
            if pack is None:
                raise BillingProviderError(f"Unknown credit pack: {item_id}")
            amount_paise = pack.inr_paise
            notes = {
                "owner_user_id": owner_user_id,
                "kind": "credit_pack",
                "pack_id": pack.id,
                "credits": str(pack.credits),
            }
            desc = f"ParaMe {pack.name}"

        payload: dict[str, Any] = {
            "amount": amount_paise,
            "currency": "INR",
            "description": desc,
            "notes": notes,
        }
        if customer_email:
            payload["customer"] = {"email": customer_email}
        if return_url:
            payload["callback_url"] = return_url
            payload["callback_method"] = "get"

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.razorpay.com/v1/payment_links",
                auth=(key_id, key_secret),
                json=payload,
            )
            if resp.status_code >= 400:
                raise BillingProviderError(f"Razorpay API error ({resp.status_code})")
            body = resp.json()

        return CheckoutResult(
            provider="razorpay",
            session_id=str(body.get("id") or ""),
            checkout_url=body.get("short_url"),
            amount=amount_paise,
            currency="INR",
            kind=kind,
            item_id=item_id,
            mode="live" if key_id.startswith("rzp_live_") else "sandbox",
        )

    def verify_and_parse_webhook(
        self,
        raw_body: bytes,
        headers: dict[str, str],
    ) -> NormalizedBillingEvent:
        secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip()
        if not secret:
            raise BillingProviderError("RAZORPAY_WEBHOOK_SECRET is not configured.")
        sig = _header_ci(headers, "X-Razorpay-Signature")
        if not sig:
            raise WebhookVerificationError("Missing X-Razorpay-Signature header.")
        expected = _hmac_hex(secret, raw_body)
        if not hmac.compare_digest(sig.lower(), expected.lower()):
            raise WebhookVerificationError("Invalid Razorpay webhook signature.")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise WebhookVerificationError("Invalid Razorpay webhook JSON.") from exc

        event_type = str(payload.get("event") or "").strip()
        event_id = (
            _header_ci(headers, "X-Razorpay-Event-Id")
            or str(payload.get("id") or "").strip()
            or f"rzp_{_payload_hash(raw_body)[:24]}"
        )
        pay_entity = (payload.get("payload") or {}).get("payment", {}).get("entity", {}) or {}
        sub_entity = (payload.get("payload") or {}).get("subscription", {}).get("entity", {}) or {}
        notes = pay_entity.get("notes") or sub_entity.get("notes") or {}
        owner = str(notes.get("owner_user_id") or "").strip() or None
        customer_id = str(pay_entity.get("customer_id") or sub_entity.get("customer_id") or "").strip() or None
        sub_id = str(sub_entity.get("id") or "").strip() or None
        amount = int(pay_entity.get("amount") or 0)
        currency = str(pay_entity.get("currency") or "INR").upper()
        cycle: BillingCycle = "annual" if str(notes.get("billing_cycle") or "").lower() == "annual" else "monthly"

        if event_type in ("payment.captured", "payment_link.paid", "subscription.activated", "subscription.charged"):
            if str(notes.get("kind") or "") == "credit_pack" or notes.get("pack_id"):
                pack = CREDIT_PACKS.get(str(notes.get("pack_id") or ""))
                credits = int(notes.get("credits") or (pack.credits if pack else 0))
                return NormalizedBillingEvent(
                    provider="razorpay",
                    event_id=event_id,
                    event_type=event_type,
                    owner_user_id=owner,
                    customer_id=customer_id,
                    subscription_id=sub_id,
                    plan_tier=None,
                    billing_cycle=cycle,
                    credits_to_grant=credits,
                    amount_cents=amount,
                    currency=currency,
                    action="grant_credits",
                    payload_sha256=_payload_hash(raw_body),
                    raw_metadata=notes,
                )
            tier = normalize_plan_tier(notes.get("plan_tier") or "creator_pro")
            return NormalizedBillingEvent(
                provider="razorpay",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier=tier,
                billing_cycle=cycle,
                credits_to_grant=PLANS[tier].monthly_credits,
                amount_cents=amount,
                currency=currency,
                action="activate_plan",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=notes,
            )
        if event_type in ("subscription.cancelled", "subscription.halted", "subscription.completed"):
            return NormalizedBillingEvent(
                provider="razorpay",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier="free",
                billing_cycle=cycle,
                credits_to_grant=0,
                amount_cents=0,
                currency=currency,
                action="downgrade_free",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=notes,
            )
        return NormalizedBillingEvent(
            provider="razorpay",
            event_id=event_id,
            event_type=event_type,
            owner_user_id=owner,
            customer_id=customer_id,
            subscription_id=sub_id,
            plan_tier=None,
            billing_cycle=cycle,
            credits_to_grant=0,
            amount_cents=amount,
            currency=currency,
            action="noop",
            payload_sha256=_payload_hash(raw_body),
            raw_metadata=notes,
        )


def _verify_stripe_signature(raw_body: bytes, sig_header: str, secret: str, *, tolerance_s: int = STRIPE_WEBHOOK_TOLERANCE_S) -> None:
    if not sig_header:
        raise WebhookVerificationError("Missing Stripe-Signature header.")
    timestamp: str | None = None
    v1_sigs: list[str] = []
    for part in sig_header.split(","):
        kv = part.strip().split("=", 1)
        if len(kv) != 2:
            continue
        k, v = kv[0].strip(), kv[1].strip()
        if k == "t":
            timestamp = v
        elif k == "v1":
            v1_sigs.append(v)
    if not timestamp or not v1_sigs:
        raise WebhookVerificationError("Malformed Stripe-Signature header.")
    try:
        ts_int = int(timestamp)
    except ValueError as exc:
        raise WebhookVerificationError("Invalid Stripe-Signature timestamp.") from exc
    if abs(time.time() - ts_int) > tolerance_s:
        raise WebhookVerificationError("Stripe webhook timestamp outside tolerance window.")
    signed_payload = f"{timestamp}.".encode("utf-8") + raw_body
    expected = _hmac_hex(secret, signed_payload)
    if not any(hmac.compare_digest(expected.lower(), cand.lower()) for cand in v1_sigs):
        raise WebhookVerificationError("Invalid Stripe webhook signature.")


def build_stripe_test_signature(raw_body: bytes, secret: str, ts: int | None = None) -> str:
    timestamp = int(ts if ts is not None else time.time())
    sig = _hmac_hex(secret, f"{timestamp}.".encode("utf-8") + raw_body)
    return f"t={timestamp},v1={sig}"


class StripeProvider:
    """Stripe Billing Provider (Global: Cards, Apple/Google Pay, USD)."""

    name: BillingProviderName = "stripe"

    def _secret_key(self) -> str:
        key = os.environ.get("STRIPE_SECRET_KEY", "").strip()
        if not key:
            raise BillingProviderError("Stripe is not configured (set STRIPE_SECRET_KEY).")
        return key

    async def create_checkout(
        self,
        *,
        owner_user_id: str,
        customer_email: str | None,
        kind: Literal["subscription", "credit_pack"],
        item_id: str,
        billing_cycle: BillingCycle,
        return_url: str | None,
    ) -> CheckoutResult:
        secret = self._secret_key()
        success_url = return_url or os.environ.get("NEXT_PUBLIC_APP_URL", "http://localhost:3000") + "/dashboard/billing?status=success"
        cancel_url = return_url or os.environ.get("NEXT_PUBLIC_APP_URL", "http://localhost:3000") + "/dashboard/billing?status=cancelled"

        form: dict[str, str] = {
            "success_url": success_url,
            "cancel_url": cancel_url,
            "metadata[owner_user_id]": owner_user_id,
            "metadata[kind]": kind,
        }
        if customer_email:
            form["customer_email"] = customer_email

        if kind == "subscription":
            plan = PLANS.get(normalize_plan_tier(item_id))
            if plan is None or plan.id == "free":
                raise BillingProviderError("Select a paid plan for Stripe checkout.")
            amount = plan.annual_usd_cents if billing_cycle == "annual" else plan.monthly_usd_cents
            form.update({
                "mode": "subscription",
                "line_items[0][quantity]": "1",
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][unit_amount]": str(amount),
                "line_items[0][price_data][product_data][name]": f"ParaMe {plan.name}",
                "line_items[0][price_data][recurring][interval]": "year" if billing_cycle == "annual" else "month",
                "metadata[plan_tier]": plan.id,
                "metadata[billing_cycle]": billing_cycle,
            })
        else:
            pack = CREDIT_PACKS.get(item_id)
            if pack is None:
                raise BillingProviderError(f"Unknown credit pack: {item_id}")
            amount = pack.usd_cents
            form.update({
                "mode": "payment",
                "line_items[0][quantity]": "1",
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][unit_amount]": str(amount),
                "line_items[0][price_data][product_data][name]": f"ParaMe {pack.name}",
                "metadata[pack_id]": pack.id,
                "metadata[credits]": str(pack.credits),
            })

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.stripe.com/v1/checkout/sessions",
                headers={"Authorization": f"Bearer {secret}"},
                data=form,
            )
            if resp.status_code >= 400:
                raise BillingProviderError(f"Stripe API error ({resp.status_code})")
            body = resp.json()

        return CheckoutResult(
            provider="stripe",
            session_id=str(body.get("id") or ""),
            checkout_url=body.get("url"),
            amount=amount,
            currency="USD",
            kind=kind,
            item_id=item_id,
            mode="live" if secret.startswith("sk_live_") else "sandbox",
        )

    def verify_and_parse_webhook(
        self,
        raw_body: bytes,
        headers: dict[str, str],
    ) -> NormalizedBillingEvent:
        secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
        if not secret:
            raise BillingProviderError("STRIPE_WEBHOOK_SECRET is not configured.")
        _verify_stripe_signature(raw_body, _header_ci(headers, "Stripe-Signature"), secret)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise WebhookVerificationError("Invalid Stripe webhook JSON.") from exc

        event_id = str(payload.get("id") or "").strip()
        event_type = str(payload.get("type") or "").strip()
        obj = (payload.get("data") or {}).get("object") or {}
        metadata = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
        owner = str(metadata.get("owner_user_id") or metadata.get("clerk_user_id") or "").strip() or None
        customer_id = str(obj.get("customer") or "").strip() or None
        sub_id = str(obj.get("subscription") or (obj.get("id") if event_type.startswith("customer.subscription") else "") or "").strip() or None
        amount = int(obj.get("amount_total") or obj.get("amount_paid") or 0)
        currency = str(obj.get("currency") or "usd").upper()
        cycle: BillingCycle = "annual" if str(metadata.get("billing_cycle") or "").lower() == "annual" else "monthly"

        if event_type in ("checkout.session.completed", "invoice.paid"):
            if str(metadata.get("kind") or "") == "credit_pack" or metadata.get("pack_id"):
                pack = CREDIT_PACKS.get(str(metadata.get("pack_id") or ""))
                credits = int(metadata.get("credits") or (pack.credits if pack else 0))
                return NormalizedBillingEvent(
                    provider="stripe",
                    event_id=event_id,
                    event_type=event_type,
                    owner_user_id=owner,
                    customer_id=customer_id,
                    subscription_id=sub_id,
                    plan_tier=None,
                    billing_cycle=cycle,
                    credits_to_grant=credits,
                    amount_cents=amount,
                    currency=currency,
                    action="grant_credits",
                    payload_sha256=_payload_hash(raw_body),
                    raw_metadata=metadata,
                )
            tier = normalize_plan_tier(metadata.get("plan_tier") or "creator_pro")
            return NormalizedBillingEvent(
                provider="stripe",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier=tier,
                billing_cycle=cycle,
                credits_to_grant=PLANS[tier].monthly_credits,
                amount_cents=amount,
                currency=currency,
                action="activate_plan",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=metadata,
            )
        if event_type in ("customer.subscription.deleted", "invoice.payment_failed"):
            return NormalizedBillingEvent(
                provider="stripe",
                event_id=event_id,
                event_type=event_type,
                owner_user_id=owner,
                customer_id=customer_id,
                subscription_id=sub_id,
                plan_tier="free",
                billing_cycle=cycle,
                credits_to_grant=0,
                amount_cents=0,
                currency=currency,
                action="downgrade_free",
                payload_sha256=_payload_hash(raw_body),
                raw_metadata=metadata,
            )
        return NormalizedBillingEvent(
            provider="stripe",
            event_id=event_id,
            event_type=event_type,
            owner_user_id=owner,
            customer_id=customer_id,
            subscription_id=sub_id,
            plan_tier=None,
            billing_cycle=cycle,
            credits_to_grant=0,
            amount_cents=amount,
            currency=currency,
            action="noop",
            payload_sha256=_payload_hash(raw_body),
            raw_metadata=metadata,
        )


def get_billing_provider(name: str) -> BillingProvider:
    clean = name.strip().lower()
    if clean == "razorpay":
        return RazorpayProvider()
    if clean == "stripe":
        return StripeProvider()
    if clean == "sandbox":
        return SandboxBillingProvider()
    raise BillingProviderError(f"Unsupported billing provider: {name}")
