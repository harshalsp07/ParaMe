-- ParaMe Migration 0013: Dead-letter exponential backoff, SKIP LOCKED claim helper, and worker grants
-- Keeps NOBYPASSRLS enforcement intact on parame_app while allowing safe multi-replica replay.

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
