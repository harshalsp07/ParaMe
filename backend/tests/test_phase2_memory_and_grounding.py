"""Tests for Phase 2: Migration 0014 Memory OS v3, grounding gate, and TinyGestureStudent."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_migration_0014_defines_style_dna_beliefs_relationships_and_rls():
    sql = (
        BACKEND_DIR / "db" / "migrations" / "0014_memory_os_v3_beliefs_and_relationships.sql"
    ).read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS style_dna JSONB" in sql
    assert "ADD COLUMN IF NOT EXISTS era_bookmarks JSONB" in sql
    assert "CREATE TABLE IF NOT EXISTS persona_belief_revisions" in sql
    assert "CREATE TABLE IF NOT EXISTS visitor_relationships" in sql
    assert "ALTER TABLE persona_belief_revisions ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE visitor_relationships ENABLE ROW LEVEL SECURITY" in sql
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE persona_belief_revisions TO parame_app" in sql
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE visitor_relationships TO parame_app" in sql


def test_grounding_gate_defers_low_confidence_personal_queries_to_flywheel():
    from services.grounding_gate import evaluate_grounding

    low = evaluate_grounding("What is your favorite book from 2024?", max_rag_score=0.18, display_name="Harshal")
    assert low.is_personal_query is True
    assert low.grounded is False
    assert low.flywheel_offer is not None
    assert low.flywheel_offer["type"] == "flywheel_offer"
    assert "Harshal" in low.flywheel_offer["prompt"]

    high = evaluate_grounding("What is your favorite book from 2024?", max_rag_score=0.72, display_name="Harshal")
    assert high.grounded is True
    assert high.flywheel_offer is None

    general = evaluate_grounding("Explain WebGL2 instancing briefly", max_rag_score=0.05, display_name="Harshal")
    assert general.is_personal_query is False
    assert general.grounded is True
    assert general.flywheel_offer is None
