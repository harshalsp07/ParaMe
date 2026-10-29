-- TurnLedger MVP: Server-owned visitor session state, rolling compaction cursor,
-- and creator/visitor voice-likeness feedback ratings.

CREATE TABLE IF NOT EXISTS conversation_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    visitor_id VARCHAR(64) NOT NULL,
    session_id VARCHAR(128) NOT NULL,
    rolling_summary TEXT NOT NULL DEFAULT '',
    open_threads_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    summarized_up_to_turn INTEGER NOT NULL DEFAULT 0,
    turn_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT conversation_sessions_unique_key UNIQUE (persona_id, visitor_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_conversation_sessions_lookup
    ON conversation_sessions (persona_id, visitor_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS message_feedback (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    session_id VARCHAR(128),
    visitor_id VARCHAR(64),
    verdict VARCHAR(16) NOT NULL CHECK (verdict IN ('like_me', 'ai_slop')),
    message_excerpt TEXT NOT NULL DEFAULT '',
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_message_feedback_persona_created
    ON message_feedback (persona_id, created_at DESC);

ALTER TABLE conversation_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE message_feedback ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS conversation_sessions_tenant_policy ON conversation_sessions;
CREATE POLICY conversation_sessions_tenant_policy ON conversation_sessions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS message_feedback_tenant_policy ON message_feedback;
CREATE POLICY message_feedback_tenant_policy ON message_feedback
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
