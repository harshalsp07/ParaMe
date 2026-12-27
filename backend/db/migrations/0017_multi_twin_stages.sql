-- ParaMe Migration 0017: Multi-Twin Dyadic Stage & Duets (/stage/[stageId])
ALTER TABLE personas
    ADD COLUMN IF NOT EXISTS allow_duet_collab BOOLEAN NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS multi_twin_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    host_persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    guest_persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    topic VARCHAR(200) NOT NULL,
    mode VARCHAR(24) NOT NULL DEFAULT 'conversation' CHECK (mode IN ('conversation', 'debate', 'duet', 'time_capsule')),
    turn_cap INTEGER NOT NULL DEFAULT 16 CHECK (turn_cap >= 2 AND turn_cap <= 32),
    room_spz_r2_key TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'cancelled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_multi_twin_sessions_host
    ON multi_twin_sessions (host_persona_id, created_at DESC);

ALTER TABLE multi_twin_sessions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS multi_twin_sessions_tenant_policy ON multi_twin_sessions;
CREATE POLICY multi_twin_sessions_tenant_policy ON multi_twin_sessions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE multi_twin_sessions TO parame_app;
    END IF;
END
$$;
