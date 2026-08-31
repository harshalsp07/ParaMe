-- ==============================================================================
-- 0005_latency_breakdown.sql
-- Store per-stage voice pipeline latency breakdown and STT provider metadata
-- ==============================================================================

ALTER TABLE latency_samples ADD COLUMN IF NOT EXISTS rag_ms REAL;
ALTER TABLE latency_samples ADD COLUMN IF NOT EXISTS stt_provider TEXT;
