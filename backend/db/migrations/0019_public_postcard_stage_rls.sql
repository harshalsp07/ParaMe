-- ParaMe Migration 0019: Public read RLS policies for shareable postcards & public stages
-- Mirrors 0011_rls_app_role_policies.sql: preserves strict NOBYPASSRLS tenant isolation
-- for writes while allowing anonymous viewers on /p/[postcardId] and /stage/[stageId].

DROP POLICY IF EXISTS postcards_tenant_policy ON postcards;
DROP POLICY IF EXISTS postcards_select_policy ON postcards;
DROP POLICY IF EXISTS postcards_insert_policy ON postcards;
DROP POLICY IF EXISTS postcards_update_policy ON postcards;
DROP POLICY IF EXISTS postcards_delete_policy ON postcards;

CREATE POLICY postcards_select_policy ON postcards
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR is_public = TRUE
    );

CREATE POLICY postcards_insert_policy ON postcards
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY postcards_update_policy ON postcards
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY postcards_delete_policy ON postcards
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE OR REPLACE FUNCTION increment_public_postcard_remix(p_postcard_id UUID)
RETURNS INTEGER
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    UPDATE postcards
    SET remix_count = remix_count + 1
    WHERE id = p_postcard_id
      AND is_public = TRUE
    RETURNING remix_count;
$$;

REVOKE ALL ON FUNCTION increment_public_postcard_remix(UUID) FROM PUBLIC;

DROP POLICY IF EXISTS multi_twin_sessions_tenant_policy ON multi_twin_sessions;
DROP POLICY IF EXISTS multi_twin_sessions_select_policy ON multi_twin_sessions;
DROP POLICY IF EXISTS multi_twin_sessions_insert_policy ON multi_twin_sessions;
DROP POLICY IF EXISTS multi_twin_sessions_update_policy ON multi_twin_sessions;
DROP POLICY IF EXISTS multi_twin_sessions_delete_policy ON multi_twin_sessions;

CREATE POLICY multi_twin_sessions_select_policy ON multi_twin_sessions
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR EXISTS (
            SELECT 1
            FROM personas p
            WHERE p.id = multi_twin_sessions.host_persona_id
              AND p.is_public = TRUE
        )
    );

CREATE POLICY multi_twin_sessions_insert_policy ON multi_twin_sessions
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY multi_twin_sessions_update_policy ON multi_twin_sessions
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY multi_twin_sessions_delete_policy ON multi_twin_sessions
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT EXECUTE ON FUNCTION increment_public_postcard_remix(UUID) TO parame_app;
    END IF;
END
$$;
