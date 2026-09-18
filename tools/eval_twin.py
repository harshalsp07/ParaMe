"""Honest evaluation harness for ParaMe v2: Recall@3, MRR, refusal accuracy, and tool accuracy."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def compute_recall_at_k(expected_id: str, ranked_ids: list[str], k: int = 3) -> float:
    return 1.0 if expected_id in ranked_ids[:k] else 0.0


def compute_mrr(expected_id: str, ranked_ids: list[str]) -> float:
    for idx, item in enumerate(ranked_ids, start=1):
        if item == expected_id:
            return 1.0 / idx
    return 0.0


def summarize_eval(cases: list[dict[str, Any]]) -> dict[str, Any]:
    if not cases:
        return {
            "sample_count": 0,
            "recall_at_3": None,
            "mrr": None,
            "refusal_accuracy": None,
            "tool_accuracy": None,
        }
    n = len(cases)
    recall = sum(compute_recall_at_k(c["expected_id"], c["ranked_ids"], k=3) for c in cases) / n
    mrr = sum(compute_mrr(c["expected_id"], c["ranked_ids"]) for c in cases) / n
    refusal_cases = [c for c in cases if "expected_refusal" in c]
    tool_cases = [c for c in cases if "expected_tool" in c]
    refusal_acc = (
        sum(1.0 for c in refusal_cases if c.get("actual_refusal") == c["expected_refusal"]) / len(refusal_cases)
        if refusal_cases
        else None
    )
    tool_acc = (
        sum(1.0 for c in tool_cases if c.get("actual_tool") == c["expected_tool"]) / len(tool_cases)
        if tool_cases
        else None
    )
    return {
        "sample_count": n,
        "recall_at_3": round(recall, 4),
        "mrr": round(mrr, 4),
        "refusal_accuracy": round(refusal_acc, 4) if refusal_acc is not None else None,
        "tool_accuracy": round(tool_acc, 4) if tool_acc is not None else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="ParaMe v2 honest evaluation harness")
    parser.add_argument("--dry-run", action="store_true", help="Emit schema without fabricated metrics")
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    payload = (
        {
            "status": "dry_run_no_live_samples",
            "min_samples_required": max(10, args.samples),
            "metrics": summarize_eval([]),
        }
        if args.dry_run
        else {
            "status": "awaiting_live_endpoint",
            "min_samples_required": max(10, args.samples),
            "metrics": summarize_eval([]),
        }
    )
    encoded = json.dumps(payload, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
