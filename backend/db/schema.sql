-- ==============================================================================
-- PARAME CANONICAL POSTGRESQL + PGVECTOR DATABASE SCHEMA (0001 - 0020)
-- AUTO-CONSOLIDATED FROM backend/db/migrations/*.sql
-- Compatible with PostgreSQL 17 + pgvector (Neon / Supabase / Self-hosted)
-- NOTE: Production deployments should apply incremental changes via:
--       python -m db.migrate
-- ==============================================================================

-- ------------------------------------------------------------------------------
-- Source migration: 0001_init.sql
-- ------------------------------------------------------------------------------
-- ==============================================================================
-- 0001_init.sql
-- Initial PostgreSQL + pgvector schema (ported from backend/db/schema.sql)
-- Compatible with Neon Serverless Postgres
-- ==============================================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. Personas & Digital Twins Table
CREATE TABLE IF NOT EXISTS personas (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    clerk_user_id VARCHAR(100) UNIQUE,              -- Optional if self-hosted
    handle VARCHAR(50) UNIQUE NOT NULL,             -- e.g. 'harshal' for /u/harshal
    display_name VARCHAR(100) NOT NULL,
    bio TEXT,
    system_prompt TEXT,
    avatar_glb_url TEXT NOT NULL,                   -- Ready Player Me / Avaturn GLB URL
    avatar_provider VARCHAR(30) DEFAULT 'avaturn',  -- 'avaturn', 'rpm', 'custom'
    voice_provider VARCHAR(30) DEFAULT 'edge_tts',  -- 'edge_tts', 'custom_wav', 'fish_audio'
    voice_config JSONB DEFAULT '{"voice": "en-US-ChristopherNeural", "pitch": "+0Hz", "rate": "+0%"}'::jsonb,
    traits JSONB DEFAULT '{"humor": 0.7, "formality": 0.3, "verbosity": 0.5}'::jsonb,
    social_links JSONB DEFAULT '{}'::jsonb,
    is_public BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Multimodal Memory & Knowledge Vault (Embeddings via text-embedding-004: 768-dim)
CREATE TABLE IF NOT EXISTS persona_memories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    source_type VARCHAR(30) NOT NULL,              -- 'google_photos', 'notion', 'bio', 'chat'
    media_url TEXT,                                -- Cloudflare R2 image / file URL
    narrative_text TEXT NOT NULL,                  -- First-person memory description
    metadata JSONB DEFAULT '{}'::jsonb,            -- e.g. {"location": "Kyoto", "date": "2025-11"}
    embedding VECTOR(768),                         -- 768-dimensional vector
    captured_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Fast HNSW cosine index for sub-5ms vector similarity queries
CREATE INDEX IF NOT EXISTS idx_persona_memories_vector
    ON persona_memories USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_persona_memories_persona
    ON persona_memories (persona_id);

-- 3. Ingested Voice Samples (.wav reference files)
CREATE TABLE IF NOT EXISTS voice_samples (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    file_r2_url TEXT NOT NULL,
    duration_seconds FLOAT NOT NULL,
    sample_rate INT DEFAULT 44100,
    status VARCHAR(20) DEFAULT 'active',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 4. Omnichannel Conversation & Message Logs
CREATE TABLE IF NOT EXISTS conversation_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    channel VARCHAR(30) NOT NULL,                  -- 'web', 'whatsapp', 'telegram', 'discord'
    session_id VARCHAR(100) NOT NULL,
    sender_type VARCHAR(20) NOT NULL,              -- 'user', 'persona', 'human_takeover'
    message_text TEXT NOT NULL,
    is_audio BOOLEAN DEFAULT false,
    audio_url TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_conversation_session
    ON conversation_logs (session_id, created_at);

-- 5. Human-in-the-Loop Live Takeover Sessions
CREATE TABLE IF NOT EXISTS takeover_sessions (
    session_id VARCHAR(100) PRIMARY KEY,
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    channel VARCHAR(30) NOT NULL,
    is_active BOOLEAN DEFAULT true,
    triggered_by TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- ------------------------------------------------------------------------------
-- Source migration: 0002_digital_self.sql
-- ------------------------------------------------------------------------------
-- ==============================================================================
-- 0002_digital_self.sql
-- ParaMe 2.0 Digital Self schema expansion (idempotent)
-- ==============================================================================

-- 1. Hybrid search (FTS) + guarded halfvec(768) upgrade on persona_memories
ALTER TABLE persona_memories
    ADD COLUMN IF NOT EXISTS fts tsvector
        GENERATED ALWAYS AS (to_tsvector('english', narrative_text)) STORED;

CREATE INDEX IF NOT EXISTS idx_persona_memories_fts
    ON persona_memories USING gin (fts);

DO $$
DECLARE
    vec_version TEXT;
    major_ver INT := 0;
    minor_ver INT := 0;
    current_type TEXT;
BEGIN
    SELECT extversion INTO vec_version
    FROM pg_extension
    WHERE extname = 'vector';

    IF vec_version IS NOT NULL THEN
        SELECT m[1]::INT, m[2]::INT
        INTO major_ver, minor_ver
        FROM regexp_match(vec_version, '^([0-9]+)\.([0-9]+)') AS m;
        major_ver := COALESCE(major_ver, 0);
        minor_ver := COALESCE(minor_ver, 0);
    END IF;

    IF major_ver > 0 OR (major_ver = 0 AND minor_ver >= 7) THEN
        SELECT format_type(a.atttypid, a.atttypmod) INTO current_type
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND c.relname = 'persona_memories'
          AND a.attname = 'embedding'
          AND NOT a.attisdropped;

        IF current_type IS DISTINCT FROM 'halfvec(768)' THEN
            DROP INDEX IF EXISTS idx_persona_memories_vector;
            ALTER TABLE persona_memories
                ALTER COLUMN embedding TYPE halfvec(768)
                USING embedding::halfvec(768);
        END IF;

        CREATE INDEX IF NOT EXISTS idx_persona_memories_vector
            ON persona_memories USING hnsw (embedding halfvec_cosine_ops);
    END IF;
END
$$;

-- 2. Extend personas with active avatar/voice pointers and consent verification
ALTER TABLE personas
    ADD COLUMN IF NOT EXISTS active_avatar_id UUID NULL,
    ADD COLUMN IF NOT EXISTS active_voice_version INT DEFAULT 0,
    ADD COLUMN IF NOT EXISTS consent_verified_at TIMESTAMPTZ NULL,
    ADD COLUMN IF NOT EXISTS consent_embedding_key TEXT NULL;

-- 3. Versioned 3D avatars (Gaussian splats and GLB meshes)
CREATE TABLE IF NOT EXISTS avatars (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('splat', 'glb')),
    r2_key TEXT NOT NULL,
    iris_key TEXT,
    preview_key TEXT,
    version INT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'building', 'ready', 'failed')),
    metrics JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (persona_id, version)
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'fk_personas_active_avatar'
          AND conrelid = 'personas'::regclass
    ) THEN
        ALTER TABLE personas
            ADD CONSTRAINT fk_personas_active_avatar
            FOREIGN KEY (active_avatar_id) REFERENCES avatars(id) ON DELETE SET NULL;
    END IF;
END
$$;

-- 4. Multi-tier voice models
CREATE TABLE IF NOT EXISTS voice_models (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    tier TEXT CHECK (tier IN ('t1_ref', 't2_piper', 'rvc', 'seed_vc_ref')),
    provider TEXT NOT NULL,
    version INT NOT NULL,
    r2_key TEXT NOT NULL,
    transcript TEXT,
    ref_id TEXT,
    status TEXT,
    metrics JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_voice_models_persona
    ON voice_models (persona_id, tier, version);

-- 5. Generated songs & lip-sync expression tracks
CREATE TABLE IF NOT EXISTS songs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    prompt JSONB NOT NULL,
    title TEXT NOT NULL,
    lyrics TEXT NOT NULL,
    lyric_timings JSONB DEFAULT '[]'::jsonb,
    mix_key TEXT,
    vocals_key TEXT,
    expressions_key TEXT,
    cover_key TEXT,
    duration_s REAL,
    provider TEXT,
    status TEXT CHECK (status IN (
        'queued',
        'lyrics',
        'composing',
        'separating',
        'converting',
        'mixing',
        'animating',
        'ready',
        'failed'
    )),
    plays INT DEFAULT 0,
    prompt_hash TEXT UNIQUE NOT NULL,
    visitor_id TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_songs_persona
    ON songs (persona_id, created_at DESC);

-- 6. Async job tracking (Modal / background workers)
CREATE TABLE IF NOT EXISTS jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL DEFAULT 0,
    stage TEXT,
    payload JSONB DEFAULT '{}'::jsonb,
    result JSONB,
    error TEXT,
    modal_call_id TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_jobs_persona_status
    ON jobs (persona_id, status);

-- 7. Free-tier / spend accounting ledger
CREATE TABLE IF NOT EXISTS usage_ledger (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL,
    job_id UUID NULL,
    units REAL NOT NULL,
    est_cost_cents REAL NOT NULL,
    month DATE NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_usage_ledger_month_provider
    ON usage_ledger (month, provider);

-- 8. Real measured latency telemetry for landing-page metrics
CREATE TABLE IF NOT EXISTS latency_samples (
    id BIGSERIAL PRIMARY KEY,
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    tier TEXT,
    e2e_ms REAL,
    stt_ms REAL,
    llm_ttft_ms REAL,
    tts_ttfb_ms REAL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_latency_samples_persona
    ON latency_samples (persona_id, created_at DESC);

-- 9. Guided voice recording takes & QC metrics
CREATE TABLE IF NOT EXISTS voice_takes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID REFERENCES personas(id) ON DELETE CASCADE,
    prompt_id TEXT NOT NULL,
    kind TEXT CHECK (kind IN ('consent', 'speech', 'singing')),
    r2_key TEXT NOT NULL,
    duration_s REAL,
    rms_db REAL,
    peak_db REAL,
    noise_floor_db REAL,
    accepted BOOL DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_voice_takes_persona
    ON voice_takes (persona_id, kind);

-- ------------------------------------------------------------------------------
-- Source migration: 0003_usage_ledger_unique.sql
-- ------------------------------------------------------------------------------
-- ==============================================================================
-- 0003_usage_ledger_unique.sql
-- Enforce atomic idempotency per (provider, job_id) for non-null job_id rows
-- ==============================================================================

CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_ledger_provider_job_id
    ON usage_ledger (provider, job_id)
    WHERE job_id IS NOT NULL;

-- ------------------------------------------------------------------------------
-- Source migration: 0004_better_auth.sql
-- ------------------------------------------------------------------------------
create table if not exists "user" ("id" text not null primary key, "name" text not null, "email" text not null unique, "emailVerified" boolean not null, "image" text, "createdAt" timestamptz default CURRENT_TIMESTAMP not null, "updatedAt" timestamptz default CURRENT_TIMESTAMP not null);

create table if not exists "session" ("id" text not null primary key, "expiresAt" timestamptz not null, "token" text not null unique, "createdAt" timestamptz default CURRENT_TIMESTAMP not null, "updatedAt" timestamptz not null, "ipAddress" text, "userAgent" text, "userId" text not null references "user" ("id") on delete cascade);

create table if not exists "account" ("id" text not null primary key, "accountId" text not null, "providerId" text not null, "userId" text not null references "user" ("id") on delete cascade, "accessToken" text, "refreshToken" text, "idToken" text, "accessTokenExpiresAt" timestamptz, "refreshTokenExpiresAt" timestamptz, "scope" text, "password" text, "createdAt" timestamptz default CURRENT_TIMESTAMP not null, "updatedAt" timestamptz not null);

create table if not exists "verification" ("id" text not null primary key, "identifier" text not null, "value" text not null, "expiresAt" timestamptz not null, "createdAt" timestamptz default CURRENT_TIMESTAMP not null, "updatedAt" timestamptz not null);

create table if not exists "jwks" ("id" text not null primary key, "publicKey" text not null, "privateKey" text not null, "createdAt" timestamptz not null, "expiresAt" timestamptz, "alg" text, "crv" text);

create index if not exists "session_userId_idx" on "session" ("userId");

create index if not exists "account_userId_idx" on "account" ("userId");

create index if not exists "verification_identifier_idx" on "verification" ("identifier");

-- ------------------------------------------------------------------------------
-- Source migration: 0005_latency_breakdown.sql
-- ------------------------------------------------------------------------------
-- ==============================================================================
-- 0005_latency_breakdown.sql
-- Store per-stage voice pipeline latency breakdown and STT provider metadata
-- ==============================================================================

ALTER TABLE latency_samples ADD COLUMN IF NOT EXISTS rag_ms REAL;
ALTER TABLE latency_samples ADD COLUMN IF NOT EXISTS stt_provider TEXT;

-- ------------------------------------------------------------------------------
-- Source migration: 0006_connectors_and_temporal_memory.sql
-- ------------------------------------------------------------------------------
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

-- ------------------------------------------------------------------------------
-- Source migration: 0007_multitenancy_consent_and_billing.sql
-- ------------------------------------------------------------------------------
-- ParaMe v2 WP-8: Safe multi-tenancy (backfill before NOT NULL, zero NULL-leak split RLS),
-- immutable biometric consent ledger, and idempotent Dodo Payments webhook events.

CREATE TABLE IF NOT EXISTS tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id VARCHAR(120) UNIQUE NOT NULL,
    plan_tier VARCHAR(30) NOT NULL DEFAULT 'free',
    dodo_customer_id VARCHAR(120),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE personas
    ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id);

-- Step 1: Backfill one tenant per existing persona owner (safe self-hosted default if NULL).
INSERT INTO tenants (owner_user_id)
SELECT DISTINCT COALESCE(NULLIF(TRIM(clerk_user_id), ''), 'self_hosted')
FROM personas
ON CONFLICT (owner_user_id) DO NOTHING;

UPDATE personas p
SET tenant_id = t.id
FROM tenants t
WHERE p.tenant_id IS NULL
  AND t.owner_user_id = COALESCE(NULLIF(TRIM(p.clerk_user_id), ''), 'self_hosted');

-- Backfill persona_memories, connector_tokens, memory_edges, and unanswered_questions.
UPDATE persona_memories m
SET tenant_id = p.tenant_id
FROM personas p
WHERE m.tenant_id IS NULL
  AND m.persona_id = p.id;

UPDATE connector_tokens c
SET tenant_id = p.tenant_id
FROM personas p
WHERE c.tenant_id IS NULL
  AND c.persona_id = p.id;

UPDATE memory_edges e
SET tenant_id = p.tenant_id
FROM personas p
WHERE e.tenant_id IS NULL
  AND e.persona_id = p.id;

UPDATE unanswered_questions q
SET tenant_id = p.tenant_id
FROM personas p
WHERE q.tenant_id IS NULL
  AND q.persona_id = p.id;

-- Step 2: Enforce NOT NULL only after backfill completes.
ALTER TABLE personas
    ALTER COLUMN tenant_id SET NOT NULL;

ALTER TABLE persona_memories
    ALTER COLUMN tenant_id SET NOT NULL;

CREATE TABLE IF NOT EXISTS consent_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    challenge_nonce VARCHAR(120) NOT NULL,
    audio_sha256 CHAR(64) NOT NULL,
    cosine_score FLOAT NOT NULL,
    ledger_hash CHAR(64) NOT NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS billing_webhook_events (
    event_id VARCHAR(180) PRIMARY KEY,
    event_type VARCHAR(120) NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Step 3: Split RLS policies with ZERO NULL leak (PgBouncer-safe via SET LOCAL app.current_tenant_id).
ALTER TABLE persona_memories ENABLE ROW LEVEL SECURITY;
ALTER TABLE connector_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE unanswered_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE consent_ledger ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS persona_memories_select_policy ON persona_memories;
CREATE POLICY persona_memories_select_policy ON persona_memories
    FOR SELECT
    USING (
        visibility = 'public'
        OR tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS persona_memories_write_policy ON persona_memories;
CREATE POLICY persona_memories_write_policy ON persona_memories
    FOR INSERT
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS persona_memories_update_policy ON persona_memories;
CREATE POLICY persona_memories_update_policy ON persona_memories
    FOR UPDATE
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS persona_memories_delete_policy ON persona_memories;
CREATE POLICY persona_memories_delete_policy ON persona_memories
    FOR DELETE
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DROP POLICY IF EXISTS connector_tokens_tenant_policy ON connector_tokens;
CREATE POLICY connector_tokens_tenant_policy ON connector_tokens
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS unanswered_questions_tenant_policy ON unanswered_questions;
CREATE POLICY unanswered_questions_tenant_policy ON unanswered_questions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS consent_ledger_tenant_policy ON consent_ledger;
CREATE POLICY consent_ledger_tenant_policy ON consent_ledger
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

-- ------------------------------------------------------------------------------
-- Source migration: 0008_memory_os_and_identity.sql
-- ------------------------------------------------------------------------------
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

-- ------------------------------------------------------------------------------
-- Source migration: 0009_turnledger_sessions.sql
-- ------------------------------------------------------------------------------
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

-- ------------------------------------------------------------------------------
-- Source migration: 0010_billing_credits_devices_privacy.sql
-- ------------------------------------------------------------------------------
-- ParaMe 1000x Migration 0010:
-- Durable device pairing, room backdrops, versioned audio clips,
-- subscriptions, double-entry credit ledger, provider-agnostic payment events,
-- usage quotas, API keys, verifiable raw-frame deletion receipts, and analytics events.

CREATE TABLE IF NOT EXISTS device_pair_tickets (
    code_hash CHAR(64) PRIMARY KEY,
    owner_user_id VARCHAR(120) NOT NULL,
    persona_handle VARCHAR(50) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS paired_devices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id VARCHAR(120) NOT NULL,
    persona_handle VARCHAR(50) NOT NULL,
    token_hash CHAR(64) UNIQUE NOT NULL,
    token_prefix VARCHAR(16) NOT NULL,
    device_name VARCHAR(80) NOT NULL DEFAULT 'ParaMe Capture Android',
    last_seen_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_paired_devices_owner
    ON paired_devices (owner_user_id, created_at DESC)
    WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS room_backdrops (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name VARCHAR(80) NOT NULL,
    format VARCHAR(12) NOT NULL CHECK (format IN ('sog', 'spz')),
    asset_url TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    size_bytes BIGINT NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_room_backdrops_persona
    ON room_backdrops (persona_id, created_at DESC)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS audio_clips (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL CHECK (kind IN ('voice_sample', 'tts_preview', 'consent', 'buddy_note')),
    voice_version VARCHAR(64),
    storage_key TEXT,
    audio_url TEXT,
    duration_s DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    quality_score DOUBLE PRECISION,
    audioseal_verified BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audio_clips_persona
    ON audio_clips (persona_id, created_at DESC)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id VARCHAR(120) NOT NULL,
    provider VARCHAR(24) NOT NULL CHECK (provider IN ('razorpay', 'stripe', 'dodo', 'sandbox')),
    provider_subscription_id VARCHAR(180),
    provider_customer_id VARCHAR(180),
    plan_tier VARCHAR(30) NOT NULL DEFAULT 'free' CHECK (plan_tier IN ('free', 'creator_pro', 'pro', 'studio', 'team')),
    billing_cycle VARCHAR(16) NOT NULL DEFAULT 'monthly' CHECK (billing_cycle IN ('monthly', 'annual')),
    currency VARCHAR(8) NOT NULL DEFAULT 'USD',
    amount_cents INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'past_due', 'cancelled', 'expired', 'paused', 'trialing')),
    cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
    current_period_start TIMESTAMPTZ,
    current_period_end TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT subscriptions_tenant_unique UNIQUE (tenant_id)
);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    entry_type VARCHAR(24) NOT NULL CHECK (entry_type IN ('grant', 'purchase', 'reserve', 'commit', 'refund', 'adjust')),
    delta_credits INTEGER NOT NULL,
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    idempotency_key VARCHAR(180) NOT NULL UNIQUE,
    ref_job_id VARCHAR(120),
    description VARCHAR(240) NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_credit_ledger_tenant_created
    ON credit_ledger (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS payment_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider VARCHAR(24) NOT NULL CHECK (provider IN ('razorpay', 'stripe', 'dodo', 'sandbox')),
    event_id VARCHAR(180) NOT NULL,
    event_type VARCHAR(120) NOT NULL,
    tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL,
    amount_cents INTEGER,
    currency VARCHAR(8),
    status VARCHAR(24) NOT NULL DEFAULT 'processed',
    payload_sha256 CHAR(64),
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT payment_events_provider_event_unique UNIQUE (provider, event_id)
);

CREATE INDEX IF NOT EXISTS idx_payment_events_tenant_received
    ON payment_events (tenant_id, received_at DESC);

CREATE TABLE IF NOT EXISTS usage_quotas (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    period_key VARCHAR(16) NOT NULL,
    metric_name VARCHAR(64) NOT NULL,
    used_value BIGINT NOT NULL DEFAULT 0,
    limit_value BIGINT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, period_key, metric_name)
);

CREATE TABLE IF NOT EXISTS api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    owner_user_id VARCHAR(120) NOT NULL,
    label VARCHAR(80) NOT NULL,
    key_prefix VARCHAR(20) NOT NULL,
    key_hash CHAR(64) UNIQUE NOT NULL,
    scopes JSONB NOT NULL DEFAULT '["read:twin","chat:twin"]'::jsonb,
    last_used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_api_keys_tenant
    ON api_keys (tenant_id, created_at DESC)
    WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS raw_frame_deletion_receipts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    job_id VARCHAR(120),
    asset_prefix VARCHAR(240) NOT NULL,
    deleted_count INTEGER NOT NULL DEFAULT 0 CHECK (deleted_count >= 0),
    receipt_sha256 CHAR(64) NOT NULL,
    verified_by VARCHAR(64) NOT NULL DEFAULT 'ephemeral_purge_worker',
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_deletion_receipts_persona
    ON raw_frame_deletion_receipts (persona_id, deleted_at DESC);

CREATE TABLE IF NOT EXISTS analytics_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    event_name VARCHAR(64) NOT NULL,
    channel VARCHAR(32) NOT NULL DEFAULT 'web',
    visitor_id VARCHAR(64),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_analytics_events_persona_created
    ON analytics_events (persona_id, created_at DESC);

-- Enable RLS with strict zero-NULL-leak tenant isolation on all new tenant-owned tables.
ALTER TABLE room_backdrops ENABLE ROW LEVEL SECURITY;
ALTER TABLE audio_clips ENABLE ROW LEVEL SECURITY;
ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE usage_quotas ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE raw_frame_deletion_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE analytics_events ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS room_backdrops_tenant_policy ON room_backdrops;
CREATE POLICY room_backdrops_tenant_policy ON room_backdrops
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS audio_clips_tenant_policy ON audio_clips;
CREATE POLICY audio_clips_tenant_policy ON audio_clips
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS subscriptions_tenant_policy ON subscriptions;
CREATE POLICY subscriptions_tenant_policy ON subscriptions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS credit_ledger_tenant_policy ON credit_ledger;
CREATE POLICY credit_ledger_tenant_policy ON credit_ledger
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS usage_quotas_tenant_policy ON usage_quotas;
CREATE POLICY usage_quotas_tenant_policy ON usage_quotas
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS api_keys_tenant_policy ON api_keys;
CREATE POLICY api_keys_tenant_policy ON api_keys
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS deletion_receipts_tenant_policy ON raw_frame_deletion_receipts;
CREATE POLICY deletion_receipts_tenant_policy ON raw_frame_deletion_receipts
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS analytics_events_tenant_policy ON analytics_events;
CREATE POLICY analytics_events_tenant_policy ON analytics_events
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

-- Source migration: 0011_rls_app_role_policies.sql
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

-- Source migration: 0012_api_key_expiry_and_dead_letters.sql
ALTER TABLE api_keys
    ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_api_keys_active_expires
    ON api_keys (expires_at)
    WHERE revoked_at IS NULL AND expires_at IS NOT NULL;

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
      AND (ak.expires_at IS NULL OR ak.expires_at > NOW())
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION resolve_active_api_key(CHAR(64)) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS side_effect_dead_letters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL,
    kind VARCHAR(32) NOT NULL CHECK (kind IN ('credit_refund', 'r2_delete')),
    ref_id VARCHAR(160) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    attempts INTEGER NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    last_error VARCHAR(240) NOT NULL DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'resolved', 'abandoned')),
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_dead_letters_pending_created
    ON side_effect_dead_letters (status, created_at ASC)
    WHERE status = 'pending';

ALTER TABLE side_effect_dead_letters ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS side_effect_dead_letters_tenant_policy ON side_effect_dead_letters;
CREATE POLICY side_effect_dead_letters_tenant_policy ON side_effect_dead_letters
    FOR ALL
    USING (
        tenant_id IS NOT NULL
        AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id IS NOT NULL
        AND tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT EXECUTE ON FUNCTION resolve_active_api_key(CHAR(64)) TO parame_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE side_effect_dead_letters TO parame_app;
    END IF;
END
$$;

-- ------------------------------------------------------------------------------
-- Source migration: 0013_dead_letter_backoff_and_worker.sql
-- ------------------------------------------------------------------------------
ALTER TABLE side_effect_dead_letters
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ADD COLUMN IF NOT EXISTS max_attempts INTEGER NOT NULL DEFAULT 8 CHECK (max_attempts >= 1);

CREATE INDEX IF NOT EXISTS idx_dead_letters_due
    ON side_effect_dead_letters (next_attempt_at ASC)
    WHERE status = 'pending';

CREATE OR REPLACE FUNCTION claim_due_dead_letters(p_limit INT DEFAULT 20)
RETURNS SETOF side_effect_dead_letters
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT *
    FROM side_effect_dead_letters
    WHERE status = 'pending'
      AND next_attempt_at <= NOW()
    ORDER BY next_attempt_at ASC
    LIMIT LEAST(GREATEST(p_limit, 1), 100)
    FOR UPDATE SKIP LOCKED;
$$;

REVOKE ALL ON FUNCTION claim_due_dead_letters(INT) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT EXECUTE ON FUNCTION claim_due_dead_letters(INT) TO parame_app;
    END IF;
END
$$;


-- ------------------------------------------------------------------------------
-- Source migration: 0014_memory_os_v3_beliefs_and_relationships.sql
-- ------------------------------------------------------------------------------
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


-- ------------------------------------------------------------------------------
-- Source migration: 0015_twin_3d_assets_and_wardrobe.sql
-- ------------------------------------------------------------------------------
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


-- ------------------------------------------------------------------------------
-- Source migration: 0016_interactive_postcards.sql
-- ------------------------------------------------------------------------------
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


-- ------------------------------------------------------------------------------
-- Source migration: 0017_multi_twin_stages.sql
-- ------------------------------------------------------------------------------
-- ParaMe Migration 0017: Multi-Twin Dyadic Stage & Duets (/stage/[stageId])
ALTER TABLE personas
    ADD COLUMN IF NOT EXISTS allow_duet_collab BOOLEAN NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS multi_twin_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    host_persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    guest_persona_id UUID NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    topic VARCHAR(200) NOT NULL,
    mode VARCHAR(24) NOT NULL DEFAULT 'conversation' CHECK (mode IN ('conversation', 'debate', 'duet', 'time_capsule')),
    turn_cap INTEGER NOT NULL DEFAULT 16 CHECK (turn_cap >= 2 AND turn_cap <= 32),
    room_spz_r2_key TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'cancelled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_multi_twin_sessions_host
    ON multi_twin_sessions (host_persona_id, created_at DESC);

ALTER TABLE multi_twin_sessions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS multi_twin_sessions_tenant_policy ON multi_twin_sessions;
CREATE POLICY multi_twin_sessions_tenant_policy ON multi_twin_sessions
    FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE multi_twin_sessions TO parame_app;
    END IF;
END
$$;


-- ------------------------------------------------------------------------------
-- Source migration: 0018_live_pulse_presence.sql
-- ------------------------------------------------------------------------------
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

-- Source migration: 0019_public_postcard_stage_rls.sql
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

-- ------------------------------------------------------------------------------
-- Source migration: 0020_public_assets_pulse_rls.sql
-- ------------------------------------------------------------------------------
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
