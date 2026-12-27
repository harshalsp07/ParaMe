-- ParaMe Migration 0018: Privacy-First Live Pulse Presence
-- Stores ONLY opt-in ambient cues (Spotify track label, calendar busy/free bool ONLY, 15s voice memo).
CREATE TABLE IF NOT EXISTS persona_live_pulse (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL CHECK (kind IN ('spotify_status', 'calendar_busy', 'voice_memo')),
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    expires_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (persona_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_persona_live_pulse_expires
    ON persona_live_pulse (expires_at);

ALTER TABLE persona_live_pulse ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS persona_live_pulse_tenant_policy ON persona_live_pulse;
CREATE POLICY persona_live_pulse_tenant_policy ON persona_live_pulse
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE persona_live_pulse TO parame_app;
    END IF;
END
$$;
