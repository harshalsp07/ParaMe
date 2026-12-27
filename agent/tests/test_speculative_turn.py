"""TDD tests for 2-stage speculative turn-taking and <20ms barge-in cancellation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def test_speculative_stage1_triggers_after_stable_4_words_max_twice():
    from speculative_turn import SpeculativeTurnController

    ctrl = SpeculativeTurnController(min_words=4, stable_ms=150, max_prefetches_per_turn=2)
    # Too short
    assert ctrl.should_prefetch("hey what", now_ms=0) is False
    # Meets word count, starts stability clock
    assert ctrl.should_prefetch("hey what are you", now_ms=100) is False
    assert ctrl.should_prefetch("hey what are you", now_ms=200) is False
    # Stable >= 150 ms -> fire prefetch #1
    assert ctrl.should_prefetch("hey what are you", now_ms=260) is True
    # Duplicate partial does not re-fire
    assert ctrl.should_prefetch("hey what are you", now_ms=400) is False
    # Updated partial -> fire prefetch #2
    assert ctrl.should_prefetch("hey what are you building right now", now_ms=500) is False
    assert ctrl.should_prefetch("hey what are you building right now", now_ms=660) is True
    # Third distinct partial blocked by max_prefetches_per_turn=2
    assert ctrl.should_prefetch("hey what are you building right now man", now_ms=800) is False
    assert ctrl.should_prefetch("hey what are you building right now man", now_ms=980) is False


def test_speculative_stage2_commit_overlap_and_cancel():
    from speculative_turn import SpeculativeTurnController, normalized_token_overlap

    assert normalized_token_overlap("tell me about parame", "Tell me about ParaMe!") == 1.0
    assert normalized_token_overlap("tell me about parame", "sing a rock song") < 0.5

    ctrl = SpeculativeTurnController(eot_threshold=0.80, commit_overlap=0.85)
    assert ctrl.should_prestream("tell me about parame", eot_prob=0.55) is False
    assert ctrl.should_prestream("tell me about parame", eot_prob=0.82) is True
    ctrl.mark_prestream_started("tell me about parame")

    assert ctrl.evaluate_final("Tell me about ParaMe?") == "commit"
    assert ctrl.evaluate_final("actually tell me about rust") == "cancel"

    flush = ctrl.cancel_on_barge_in()
    assert flush["type"] == "audio_epoch_flush"
    assert ctrl.active_prestream_text is None
