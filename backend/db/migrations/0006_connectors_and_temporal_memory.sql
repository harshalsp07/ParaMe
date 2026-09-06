-- ParaMe v2 WP-7: Connector token vault, temporal memory extensions, memory graph edges, and flywheel questions.

CREATE TABLE IF NOT EXISTS connector_tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID,
    provider VARCHAR(40) NOT NULL,
    encrypted_access_token TEXT NOT NULL,
    encrypted_refresh_token TEXT,
    cursor_state JSONB NOT NULL DEFAULT '{}'::jsonb,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (persona_id, provider)
);

ALTER TABLE persona_memories
    ADD COLUMN IF NOT EXISTS tenant_id UUID,
    ADD COLUMN IF NOT EXISTS external_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS media_r2_key TEXT,
    ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(80),
    ADD COLUMN IF NOT EXISTS valid_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ADD COLUMN IF NOT EXISTS valid_until TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS entity_tags TEXT[] NOT NULL DEFAULT '{}'::text[],
    ADD COLUMN IF NOT EXISTS visibility VARCHAR(20) NOT NULL DEFAULT 'public',
    ADD COLUMN IF NOT EXISTS visitor_id VARCHAR(120);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'persona_memories_visibility_check'
    ) THEN
        ALTER TABLE persona_memories
            ADD CONSTRAINT persona_memories_visibility_check
            CHECK (visibility IN ('public', 'owner_only', 'visitor'));
    END IF;
END$$;

CREATE UNIQUE INDEX IF NOT EXISTS idx_persona_memories_external_unique
    ON persona_memories (persona_id, source_type, external_id)
    WHERE external_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_persona_memories_entity_tags
    ON persona_memories USING gin (entity_tags);

CREATE TABLE IF NOT EXISTS memory_edges (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID,
    source_memory_id UUID NOT NULL REFERENCES persona_memories(id) ON DELETE CASCADE,
    target_memory_id UUID NOT NULL REFERENCES persona_memories(id) ON DELETE CASCADE,
    relation VARCHAR(64) NOT NULL,
    valid_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    valid_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_memory_edges_persona_source
    ON memory_edges (persona_id, source_memory_id)
    WHERE valid_until IS NULL;

CREATE TABLE IF NOT EXISTS unanswered_questions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID,
    question TEXT NOT NULL,
    max_rag_score FLOAT NOT NULL DEFAULT 0.0,
    answer_text TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'dismissed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    answered_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_unanswered_questions_persona_status
    ON unanswered_questions (persona_id, status, created_at DESC);
