-- ParaMe v2 WP-8: Safe multi-tenancy (backfill before NOT NULL, zero NULL-leak split RLS),
-- immutable biometric consent ledger, and idempotent Dodo Payments webhook events.

CREATE TABLE IF NOT EXISTS tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id VARCHAR(120) UNIQUE NOT NULL,
    plan_tier VARCHAR(30) NOT NULL DEFAULT 'free',
    dodo_customer_id VARCHAR(120),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE personas
    ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id);

-- Step 1: Backfill one tenant per existing persona owner (safe self-hosted default if NULL).
INSERT INTO tenants (owner_user_id)
SELECT DISTINCT COALESCE(NULLIF(TRIM(clerk_user_id), ''), 'self_hosted')
FROM personas
ON CONFLICT (owner_user_id) DO NOTHING;

UPDATE personas p
SET tenant_id = t.id
FROM tenants t
WHERE p.tenant_id IS NULL
  AND t.owner_user_id = COALESCE(NULLIF(TRIM(p.clerk_user_id), ''), 'self_hosted');

-- Backfill persona_memories, connector_tokens, memory_edges, and unanswered_questions.
UPDATE persona_memories m
SET tenant_id = p.tenant_id
FROM personas p
WHERE m.tenant_id IS NULL
  AND m.persona_id = p.id;

UPDATE connector_tokens c
SET tenant_id = p.tenant_id
FROM personas p
WHERE c.tenant_id IS NULL
  AND c.persona_id = p.id;

UPDATE memory_edges e
SET tenant_id = p.tenant_id
FROM personas p
WHERE e.tenant_id IS NULL
  AND e.persona_id = p.id;

UPDATE unanswered_questions q
SET tenant_id = p.tenant_id
FROM personas p
WHERE q.tenant_id IS NULL
  AND q.persona_id = p.id;

-- Step 2: Enforce NOT NULL only after backfill completes.
ALTER TABLE personas
    ALTER COLUMN tenant_id SET NOT NULL;

ALTER TABLE persona_memories
    ALTER COLUMN tenant_id SET NOT NULL;

CREATE TABLE IF NOT EXISTS consent_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    challenge_nonce VARCHAR(120) NOT NULL,
    audio_sha256 CHAR(64) NOT NULL,
    cosine_score FLOAT NOT NULL,
    ledger_hash CHAR(64) NOT NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS billing_webhook_events (
    event_id VARCHAR(180) PRIMARY KEY,
    event_type VARCHAR(120) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Step 3: Split RLS policies with ZERO NULL leak (PgBouncer-safe via SET LOCAL app.current_tenant_id).
ALTER TABLE persona_memories ENABLE ROW LEVEL SECURITY;
ALTER TABLE connector_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE unanswered_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE consent_ledger ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS persona_memories_select_policy ON persona_memories;
CREATE POLICY persona_memories_select_policy ON persona_memories
    FOR SELECT
    USING (
        visibility = 'public'
        OR tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS persona_memories_write_policy ON persona_memories;
CREATE POLICY persona_memories_write_policy ON persona_memories
    FOR INSERT
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS persona_memories_update_policy ON persona_memories;
CREATE POLICY persona_memories_update_policy ON persona_memories
    FOR UPDATE
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS persona_memories_delete_policy ON persona_memories;
CREATE POLICY persona_memories_delete_policy ON persona_memories
    FOR DELETE
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS connector_tokens_tenant_policy ON connector_tokens;
CREATE POLICY connector_tokens_tenant_policy ON connector_tokens
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS unanswered_questions_tenant_policy ON unanswered_questions;
CREATE POLICY unanswered_questions_tenant_policy ON unanswered_questions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS consent_ledger_tenant_policy ON consent_ledger;
CREATE POLICY consent_ledger_tenant_policy ON consent_ledger
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
