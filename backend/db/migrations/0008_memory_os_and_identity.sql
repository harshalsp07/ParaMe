-- ParaMe Memory OS v2: MemCell extensions, MemScenes, bidirectional memory_edges RLS,
-- Dynamic Core-Value Identity sessions/answers, FSRS retention, and unanswered question dedupe.

-- Step 1: Create memory_scenes before adding FK column on persona_memories.
CREATE TABLE IF NOT EXISTS memory_scenes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    entity_tags TEXT[] NOT NULL DEFAULT '{}'::text[],
    member_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_memory_scenes_persona
    ON memory_scenes (persona_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_memory_scenes_tags
    ON memory_scenes USING gin (entity_tags);

-- Step 2: Extend persona_memories with typed EverMemOS MemCell + FSRS retention columns.
ALTER TABLE persona_memories
    ADD COLUMN IF NOT EXISTS memory_type VARCHAR(32) NOT NULL DEFAULT 'world_fact',
    ADD COLUMN IF NOT EXISTS episode_summary TEXT,
    ADD COLUMN IF NOT EXISTS foresight_note TEXT,
    ADD COLUMN IF NOT EXISTS scene_id UUID REFERENCES memory_scenes(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS salience REAL NOT NULL DEFAULT 0.5,
    ADD COLUMN IF NOT EXISTS confidence REAL NOT NULL DEFAULT 0.8,
    ADD COLUMN IF NOT EXISTS stability_days REAL NOT NULL DEFAULT 30.0,
    ADD COLUMN IF NOT EXISTS recall_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_recalled_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS is_pinned BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS superseded_by UUID REFERENCES persona_memories(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'persona_memories_type_check'
    ) THEN
        ALTER TABLE persona_memories
            ADD CONSTRAINT persona_memories_type_check
            CHECK (memory_type IN (
                'world_fact', 'experience', 'core_value', 'boundary',
                'preference', 'stance', 'state', 'episode', 'qa_pair'
            ));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'persona_memories_salience_check'
    ) THEN
        ALTER TABLE persona_memories
            ADD CONSTRAINT persona_memories_salience_check
            CHECK (salience >= 0.0 AND salience <= 1.0);
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'persona_memories_confidence_check'
    ) THEN
        ALTER TABLE persona_memories
            ADD CONSTRAINT persona_memories_confidence_check
            CHECK (confidence >= 0.0 AND confidence <= 1.0);
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'persona_memories_stability_check'
    ) THEN
        ALTER TABLE persona_memories
            ADD CONSTRAINT persona_memories_stability_check
            CHECK (stability_days > 0.0);
    END IF;
END$$;

-- Step 3: Harden memory_edges (backfill any NULL tenant_id, enforce NOT NULL, split RLS, reverse index).
UPDATE memory_edges e
SET tenant_id = p.tenant_id
FROM personas p
WHERE e.tenant_id IS NULL
  AND e.persona_id = p.id;

ALTER TABLE memory_edges
    ALTER COLUMN tenant_id SET NOT NULL;

CREATE INDEX IF NOT EXISTS idx_memory_edges_persona_target
    ON memory_edges (persona_id, target_memory_id)
    WHERE valid_until IS NULL;

-- Step 4: Dynamic Core-Value & Identity Interview tables.
CREATE TABLE IF NOT EXISTS identity_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    mode VARCHAR(24) NOT NULL DEFAULT 'quick' CHECK (mode IN ('quick', 'deep', 'drilldown', 'pulse')),
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed')),
    coverage JSONB NOT NULL DEFAULT '{}'::jsonb,
    blueprint JSONB NOT NULL DEFAULT '{}'::jsonb,
    synthesized_prompt TEXT,
    proposed_traits JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_identity_sessions_persona_status
    ON identity_sessions (persona_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS identity_answers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES identity_sessions(id) ON DELETE CASCADE,
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    chapter VARCHAR(32) NOT NULL,
    question_id VARCHAR(64) NOT NULL,
    question_kind VARCHAR(24) NOT NULL DEFAULT 'open' CHECK (question_kind IN ('open', 'dilemma', 'cadence', 'boundary')),
    question_text TEXT NOT NULL,
    answer_text TEXT NOT NULL,
    visibility VARCHAR(20) NOT NULL DEFAULT 'public' CHECK (visibility IN ('public', 'owner_only')),
    extracted_memory_ids UUID[] NOT NULL DEFAULT '{}'::uuid[],
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_identity_answers_session
    ON identity_answers (session_id, created_at ASC);

-- Step 5: Active/pinned/dedupe performance indexes.
CREATE INDEX IF NOT EXISTS idx_persona_memories_active_vis_type
    ON persona_memories (persona_id, visibility, memory_type)
    WHERE valid_until IS NULL;

CREATE INDEX IF NOT EXISTS idx_persona_memories_pinned
    ON persona_memories (persona_id, is_pinned)
    WHERE is_pinned = true AND valid_until IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_unanswered_questions_open_dedupe
    ON unanswered_questions (persona_id, LOWER(TRIM(question)))
    WHERE status = 'open';

-- Step 6: Split RLS policies with ZERO NULL leak (PgBouncer-safe via SET LOCAL app.current_tenant_id).
ALTER TABLE memory_edges ENABLE ROW LEVEL SECURITY;
ALTER TABLE memory_scenes ENABLE ROW LEVEL SECURITY;
ALTER TABLE identity_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE identity_answers ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS memory_edges_select_policy ON memory_edges;
CREATE POLICY memory_edges_select_policy ON memory_edges
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR (
            EXISTS (
                SELECT 1 FROM personas p
                WHERE p.id = memory_edges.persona_id AND p.is_public = true
            )
            AND EXISTS (
                SELECT 1 FROM persona_memories ms
                WHERE ms.id = memory_edges.source_memory_id AND ms.visibility = 'public'
            )
            AND EXISTS (
                SELECT 1 FROM persona_memories mt
                WHERE mt.id = memory_edges.target_memory_id AND mt.visibility = 'public'
            )
        )
    );

DROP POLICY IF EXISTS memory_edges_write_policy ON memory_edges;
CREATE POLICY memory_edges_write_policy ON memory_edges
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS memory_edges_update_policy ON memory_edges;
CREATE POLICY memory_edges_update_policy ON memory_edges
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS memory_edges_delete_policy ON memory_edges;
CREATE POLICY memory_edges_delete_policy ON memory_edges
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS memory_scenes_select_policy ON memory_scenes;
CREATE POLICY memory_scenes_select_policy ON memory_scenes
    FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
        OR EXISTS (
            SELECT 1 FROM personas p
            WHERE p.id = memory_scenes.persona_id AND p.is_public = true
        )
    );

DROP POLICY IF EXISTS memory_scenes_write_policy ON memory_scenes;
CREATE POLICY memory_scenes_write_policy ON memory_scenes
    FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS memory_scenes_update_policy ON memory_scenes;
CREATE POLICY memory_scenes_update_policy ON memory_scenes
    FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS memory_scenes_delete_policy ON memory_scenes;
CREATE POLICY memory_scenes_delete_policy ON memory_scenes
    FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS identity_sessions_tenant_policy ON identity_sessions;
CREATE POLICY identity_sessions_tenant_policy ON identity_sessions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS identity_answers_tenant_policy ON identity_answers;
CREATE POLICY identity_answers_tenant_policy ON identity_answers
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
