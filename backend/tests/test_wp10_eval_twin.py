"""TDD tests for WP-10 honest eval harness metrics math."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.eval_twin import compute_mrr, compute_recall_at_k, summarize_eval


def test_eval_twin_metrics_and_honest_empty_summary():
    empty = summarize_eval([])
    assert empty["sample_count"] == 0
    assert empty["recall_at_3"] is None
    assert empty["mrr"] is None

    assert compute_recall_at_k("a", ["x", "a", "y"], k=3) == 1.0
    assert compute_recall_at_k("a", ["x", "y", "z", "a"], k=3) == 0.0
    assert compute_mrr("a", ["x", "a", "y"]) == 0.5

    summary = summarize_eval(
        [
            {
                "expected_id": "m1",
                "ranked_ids": ["m1", "m2"],
                "expected_refusal": False,
                "actual_refusal": False,
                "expected_tool": "show_photo",
                "actual_tool": "show_photo",
            },
            {
                "expected_id": "m2",
                "ranked_ids": ["m1", "m2"],
                "expected_refusal": True,
                "actual_refusal": True,
                "expected_tool": "none",
                "actual_tool": "show_card",
            },
        ]
    )
    assert summary["sample_count"] == 2
    assert summary["recall_at_3"] == 1.0
    assert summary["mrr"] == 0.75
    assert summary["refusal_accuracy"] == 1.0
    assert summary["tool_accuracy"] == 0.5
