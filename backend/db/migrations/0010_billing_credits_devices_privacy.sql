-- ParaMe 1000x Migration 0010:
-- Durable device pairing, room backdrops, versioned audio clips,
-- subscriptions, double-entry credit ledger, provider-agnostic payment events,
-- usage quotas, API keys, verifiable raw-frame deletion receipts, and analytics events.

CREATE TABLE IF NOT EXISTS device_pair_tickets (
    code_hash CHAR(64) PRIMARY KEY,
    owner_user_id VARCHAR(120) NOT NULL,
    persona_handle VARCHAR(50) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS paired_devices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id VARCHAR(120) NOT NULL,
    persona_handle VARCHAR(50) NOT NULL,
    token_hash CHAR(64) UNIQUE NOT NULL,
    token_prefix VARCHAR(16) NOT NULL,
    device_name VARCHAR(80) NOT NULL DEFAULT 'ParaMe Capture Android',
    last_seen_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_paired_devices_owner
    ON paired_devices (owner_user_id, created_at DESC)
    WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS room_backdrops (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    format VARCHAR(12) NOT NULL CHECK (format IN ('sog', 'spz')),
    asset_url TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    size_bytes BIGINT NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_room_backdrops_persona
    ON room_backdrops (persona_id, created_at DESC)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS audio_clips (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL CHECK (kind IN ('voice_sample', 'tts_preview', 'consent', 'buddy_note')),
    voice_version VARCHAR(64),
    storage_key TEXT,
    audio_url TEXT,
    duration_s DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    quality_score DOUBLE PRECISION,
    audioseal_verified BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audio_clips_persona
    ON audio_clips (persona_id, created_at DESC)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id VARCHAR(120) NOT NULL,
    provider VARCHAR(24) NOT NULL CHECK (provider IN ('razorpay', 'stripe', 'dodo', 'sandbox')),
    provider_subscription_id VARCHAR(180),
    provider_customer_id VARCHAR(180),
    plan_tier VARCHAR(30) NOT NULL DEFAULT 'free' CHECK (plan_tier IN ('free', 'creator_pro', 'pro', 'studio', 'team')),
    billing_cycle VARCHAR(16) NOT NULL DEFAULT 'monthly' CHECK (billing_cycle IN ('monthly', 'annual')),
    currency VARCHAR(8) NOT NULL DEFAULT 'USD',
    amount_cents INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'past_due', 'cancelled', 'expired', 'paused', 'trialing')),
    cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
    current_period_start TIMESTAMPTZ,
    current_period_end TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT subscriptions_tenant_unique UNIQUE (tenant_id)
);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    entry_type VARCHAR(24) NOT NULL CHECK (entry_type IN ('grant', 'purchase', 'reserve', 'commit', 'refund', 'adjust')),
    delta_credits INTEGER NOT NULL,
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    idempotency_key VARCHAR(180) NOT NULL UNIQUE,
    ref_job_id VARCHAR(120),
    description VARCHAR(240) NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_credit_ledger_tenant_created
    ON credit_ledger (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS payment_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider VARCHAR(24) NOT NULL CHECK (provider IN ('razorpay', 'stripe', 'dodo', 'sandbox')),
    event_id VARCHAR(180) NOT NULL,
    event_type VARCHAR(120) NOT NULL,
    tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL,
    amount_cents INTEGER,
    currency VARCHAR(8),
    status VARCHAR(24) NOT NULL DEFAULT 'processed',
    payload_sha256 CHAR(64),
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT payment_events_provider_event_unique UNIQUE (provider, event_id)
);

CREATE INDEX IF NOT EXISTS idx_payment_events_tenant_received
    ON payment_events (tenant_id, received_at DESC);

CREATE TABLE IF NOT EXISTS usage_quotas (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    period_key VARCHAR(16) NOT NULL,
    metric_name VARCHAR(64) NOT NULL,
    used_value BIGINT NOT NULL DEFAULT 0,
    limit_value BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, period_key, metric_name)
);

CREATE TABLE IF NOT EXISTS api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id VARCHAR(120) NOT NULL,
    label VARCHAR(80) NOT NULL,
    key_prefix VARCHAR(20) NOT NULL,
    key_hash CHAR(64) UNIQUE NOT NULL,
    scopes JSONB NOT NULL DEFAULT '["read:twin","chat:twin"]'::jsonb,
    last_used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_api_keys_tenant
    ON api_keys (tenant_id, created_at DESC)
    WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS raw_frame_deletion_receipts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    job_id VARCHAR(120),
    asset_prefix VARCHAR(240) NOT NULL,
    deleted_count INTEGER NOT NULL DEFAULT 0 CHECK (deleted_count >= 0),
    receipt_sha256 CHAR(64) NOT NULL,
    verified_by VARCHAR(64) NOT NULL DEFAULT 'ephemeral_purge_worker',
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_deletion_receipts_persona
    ON raw_frame_deletion_receipts (persona_id, deleted_at DESC);

CREATE TABLE IF NOT EXISTS analytics_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    event_name VARCHAR(64) NOT NULL,
    channel VARCHAR(32) NOT NULL DEFAULT 'web',
    visitor_id VARCHAR(64),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_analytics_events_persona_created
    ON analytics_events (persona_id, created_at DESC);

-- Enable RLS with strict zero-NULL-leak tenant isolation on all new tenant-owned tables.
ALTER TABLE room_backdrops ENABLE ROW LEVEL SECURITY;
ALTER TABLE audio_clips ENABLE ROW LEVEL SECURITY;
ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE usage_quotas ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE raw_frame_deletion_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE analytics_events ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS room_backdrops_tenant_policy ON room_backdrops;
CREATE POLICY room_backdrops_tenant_policy ON room_backdrops
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS audio_clips_tenant_policy ON audio_clips;
CREATE POLICY audio_clips_tenant_policy ON audio_clips
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS subscriptions_tenant_policy ON subscriptions;
CREATE POLICY subscriptions_tenant_policy ON subscriptions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS credit_ledger_tenant_policy ON credit_ledger;
CREATE POLICY credit_ledger_tenant_policy ON credit_ledger
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS usage_quotas_tenant_policy ON usage_quotas;
CREATE POLICY usage_quotas_tenant_policy ON usage_quotas
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS api_keys_tenant_policy ON api_keys;
CREATE POLICY api_keys_tenant_policy ON api_keys
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS deletion_receipts_tenant_policy ON raw_frame_deletion_receipts;
CREATE POLICY deletion_receipts_tenant_policy ON raw_frame_deletion_receipts
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS analytics_events_tenant_policy ON analytics_events;
CREATE POLICY analytics_events_tenant_policy ON analytics_events
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
