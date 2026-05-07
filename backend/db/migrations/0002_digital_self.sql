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
