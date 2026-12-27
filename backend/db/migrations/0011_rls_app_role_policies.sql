-- ParaMe Migration 0011: Non-owner RLS app-role compatibility policies
-- 1. Allow public persona active room backdrop reads (matching memory_edges/memory_scenes)
--    while keeping INSERT/UPDATE/DELETE strictly scoped to app.current_tenant_id.
-- 2. Narrow SECURITY DEFINER read-only lookup for API-key bearer authentication before
--    tenant_id is known (callers still set app.current_tenant_id before updating last_used_at).

DROP POLICY IF EXISTS room_backdrops_tenant_policy ON room_backdrops;
DROP POLICY IF EXISTS room_backdrops_select_policy ON room_backdrops;
DROP POLICY IF EXISTS room_backdrops_insert_policy ON room_backdrops;
DROP POLICY IF EXISTS room_backdrops_update_policy ON room_backdrops;
DROP POLICY IF EXISTS room_backdrops_delete_policy ON room_backdrops;

CREATE POLICY room_backdrops_select_policy ON room_backdrops
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR (
            deleted_at IS NULL
            AND is_active = TRUE
            AND EXISTS (
                SELECT 1
                FROM personas p
                WHERE p.id = room_backdrops.persona_id
                  AND p.is_public = TRUE
            )
        )
    );

CREATE POLICY room_backdrops_insert_policy ON room_backdrops
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY room_backdrops_update_policy ON room_backdrops
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

CREATE POLICY room_backdrops_delete_policy ON room_backdrops
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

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
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION resolve_active_api_key(CHAR(64)) FROM PUBLIC;
