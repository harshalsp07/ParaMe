-- ParaMe Migration 0014: Memory OS v3 (Style DNA, Era Bookmarks, Temporal Belief Revisions & Visitor Relationships)
-- Preserves strict NOBYPASSRLS tenant isolation on parame_app.

ALTER TABLE personas
    ADD COLUMN IF NOT EXISTS style_dna JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS era_bookmarks JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS persona_belief_revisions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    topic_key VARCHAR(120) NOT NULL,
    memory_id UUID REFERENCES persona_memories(id) ON DELETE SET NULL,
    previous_memory_id UUID REFERENCES persona_memories(id) ON DELETE SET NULL,
    stance_summary TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.8 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    valid_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    valid_until TIMESTAMPTZ,
    contradiction_reason VARCHAR(240),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_belief_revisions_persona_topic
    ON persona_belief_revisions (persona_id, topic_key, valid_from DESC);

CREATE TABLE IF NOT EXISTS visitor_relationships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    visitor_id VARCHAR(64) NOT NULL,
    familiarity_score REAL NOT NULL DEFAULT 0.1 CHECK (familiarity_score >= 0.0 AND familiarity_score <= 1.0),
    interaction_count INTEGER NOT NULL DEFAULT 1 CHECK (interaction_count >= 0),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    preferred_topics JSONB NOT NULL DEFAULT '[]'::jsonb,
    relationship_notes TEXT NOT NULL DEFAULT '',
    consent_granted BOOLEAN NOT NULL DEFAULT true,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (persona_id, visitor_id)
);

CREATE INDEX IF NOT EXISTS idx_visitor_relationships_persona_seen
    ON visitor_relationships (persona_id, last_seen_at DESC);

ALTER TABLE persona_belief_revisions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS persona_belief_revisions_tenant_policy ON persona_belief_revisions;
CREATE POLICY persona_belief_revisions_tenant_policy ON persona_belief_revisions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

ALTER TABLE visitor_relationships ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS visitor_relationships_tenant_policy ON visitor_relationships;
CREATE POLICY visitor_relationships_tenant_policy ON visitor_relationships
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE persona_belief_revisions TO parame_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE visitor_relationships TO parame_app;
    END IF;
END
$$;
