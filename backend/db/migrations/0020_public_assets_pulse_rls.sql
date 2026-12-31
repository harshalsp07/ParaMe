-- ParaMe Migration 0020: Public read RLS policies for equipped 3D assets & active Live Pulse
-- Mirrors 0019_public_postcard_stage_rls.sql: preserves strict NOBYPASSRLS tenant isolation
-- for writes while allowing anonymous viewers on /u/[handle] to read equipped public props
-- and non-expired public Live Pulse items.

DROP POLICY IF EXISTS twin_3d_assets_tenant_policy ON twin_3d_assets;
DROP POLICY IF EXISTS twin_3d_assets_select_policy ON twin_3d_assets;
DROP POLICY IF EXISTS twin_3d_assets_insert_policy ON twin_3d_assets;
DROP POLICY IF EXISTS twin_3d_assets_update_policy ON twin_3d_assets;
DROP POLICY IF EXISTS twin_3d_assets_delete_policy ON twin_3d_assets;

CREATE POLICY twin_3d_assets_select_policy ON twin_3d_assets
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR (
            is_equipped = TRUE
            AND EXISTS (
                SELECT 1
                FROM personas p
                WHERE p.id = twin_3d_assets.persona_id
                  AND p.is_public = TRUE
            )
        )
    );

CREATE POLICY twin_3d_assets_insert_policy ON twin_3d_assets
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY twin_3d_assets_update_policy ON twin_3d_assets
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY twin_3d_assets_delete_policy ON twin_3d_assets
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS persona_live_pulse_tenant_policy ON persona_live_pulse;
DROP POLICY IF EXISTS persona_live_pulse_select_policy ON persona_live_pulse;
DROP POLICY IF EXISTS persona_live_pulse_insert_policy ON persona_live_pulse;
DROP POLICY IF EXISTS persona_live_pulse_update_policy ON persona_live_pulse;
DROP POLICY IF EXISTS persona_live_pulse_delete_policy ON persona_live_pulse;

CREATE POLICY persona_live_pulse_select_policy ON persona_live_pulse
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR (
            expires_at > NOW()
            AND EXISTS (
                SELECT 1
                FROM personas p
                WHERE p.id = persona_live_pulse.persona_id
                  AND p.is_public = TRUE
            )
        )
    );

CREATE POLICY persona_live_pulse_insert_policy ON persona_live_pulse
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY persona_live_pulse_update_policy ON persona_live_pulse
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY persona_live_pulse_delete_policy ON persona_live_pulse
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE twin_3d_assets TO parame_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE persona_live_pulse TO parame_app;
    END IF;
END
$$;
