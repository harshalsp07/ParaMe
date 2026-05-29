-- ==============================================================================
-- 0003_usage_ledger_unique.sql
-- Enforce atomic idempotency per (provider, job_id) for non-null job_id rows
-- ==============================================================================

CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_ledger_provider_job_id
    ON usage_ledger (provider, job_id)
    WHERE job_id IS NOT NULL;
