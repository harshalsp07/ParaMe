-- ParaMe Migration 0012: API-key expiration TTL + durable side-effect dead-letter queue
-- 1. Optional expires_at on api_keys (NULL = legacy non-expiring key) with partial index.
-- 2. Update resolve_active_api_key(CHAR(64)) so expired keys immediately fail auth.
-- 3. Add side_effect_dead_letters for exhausted credit refunds and transient R2 purge failures.

ALTER TABLE api_keys
    ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_api_keys_active_expires
    ON api_keys (expires_at)
    WHERE revoked_at IS NULL AND expires_at IS NOT NULL;

CREATE OR REPLACE FUNCTION resolve_active_api_key(p_key_hash CHAR(64))
RETURNS TABLE (
    id UUID,
    tenant_id UUID,
    owner_user_id VARCHAR(120),
    scopes JSONB
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT ak.id, ak.tenant_id, ak.owner_user_id, ak.scopes
    FROM api_keys ak
    WHERE ak.key_hash = p_key_hash
      AND ak.revoked_at IS NULL
      AND (ak.expires_at IS NULL OR ak.expires_at > NOW())
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION resolve_active_api_key(CHAR(64)) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS side_effect_dead_letters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL,
    kind VARCHAR(32) NOT NULL CHECK (kind IN ('credit_refund', 'r2_delete')),
    ref_id VARCHAR(160) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    attempts INTEGER NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    last_error VARCHAR(240) NOT NULL DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'resolved', 'abandoned')),
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_dead_letters_pending_created
    ON side_effect_dead_letters (status, created_at ASC)
    WHERE status = 'pending';

ALTER TABLE side_effect_dead_letters ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS side_effect_dead_letters_tenant_policy ON side_effect_dead_letters;
CREATE POLICY side_effect_dead_letters_tenant_policy ON side_effect_dead_letters
    FOR ALL
    USING (
        tenant_id IS NOT NULL
        AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id IS NOT NULL
        AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT EXECUTE ON FUNCTION resolve_active_api_key(CHAR(64)) TO parame_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE side_effect_dead_letters TO parame_app;
    END IF;
END
$$;
