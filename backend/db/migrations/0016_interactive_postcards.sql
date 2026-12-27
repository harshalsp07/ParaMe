-- ParaMe Migration 0016: Interactive Shareable 3D Web Postcards (/p/[postcardId])
CREATE TABLE IF NOT EXISTS postcards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    title VARCHAR(120) NOT NULL,
    audio_r2_key TEXT NOT NULL,
    arkit_track_r2_key TEXT NOT NULL,
    room_spz_r2_key TEXT,
    camera_script_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    duration_ms INTEGER NOT NULL DEFAULT 0 CHECK (duration_ms >= 0 AND duration_ms <= 120000),
    is_public BOOLEAN NOT NULL DEFAULT true,
    remix_count INTEGER NOT NULL DEFAULT 0 CHECK (remix_count >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_postcards_persona_created
    ON postcards (persona_id, created_at DESC);

ALTER TABLE postcards ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS postcards_tenant_policy ON postcards;
CREATE POLICY postcards_tenant_policy ON postcards
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE postcards TO parame_app;
    END IF;
END
$$;
