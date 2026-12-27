-- ParaMe Migration 0015: 3D Assets, Props, Wearables & Wardrobe Forge (TRELLIS.2-4B + SHARP/One2Scene)
CREATE TABLE IF NOT EXISTS twin_3d_assets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL CHECK (kind IN ('prop', 'wearable', 'furniture', 'pet', 'room_vignette')),
    attach_slot VARCHAR(32),
    title VARCHAR(100) NOT NULL,
    prompt TEXT NOT NULL DEFAULT '',
    glb_r2_key TEXT,
    spz_r2_key TEXT,
    preview_png_key TEXT,
    transform_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_equipped BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_twin_3d_assets_persona_equipped
    ON twin_3d_assets (persona_id, is_equipped, created_at DESC);

ALTER TABLE twin_3d_assets ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS twin_3d_assets_tenant_policy ON twin_3d_assets;
CREATE POLICY twin_3d_assets_tenant_policy ON twin_3d_assets
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE twin_3d_assets TO parame_app;
    END IF;
END
$$;
