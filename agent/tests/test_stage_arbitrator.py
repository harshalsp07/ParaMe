"""Tests for Multi-Twin StageArbitrator & duet lyric tag parser."""

from __future__ import annotations

import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def test_stage_arbitrator_alternates_stereo_pan_and_enforces_turn_cap():
    from stage_arbitrator import StageArbitrator

    arb = StageArbitrator(host_handle="harshal", guest_handle="friend", turn_cap=4)
    t1 = arb.next_turn()
    assert t1["speaker"] == "host" and t1["stereo_pan"] == -0.35
    t2 = arb.next_turn("Hey!")
    assert t2["speaker"] == "guest" and t2["stereo_pan"] == 0.35
    t3 = arb.next_turn("Yo!")
    t4 = arb.next_turn("Cool!")
    assert t3["done"] is False and t4["done"] is False
    t5 = arb.next_turn("Bye!")
    assert t5["done"] is True
    assert t5["reason"] == "turn_cap_reached"


def test_parse_duet_script_splits_verse_a_verse_b_and_chorus_both():
    from stage_arbitrator import parse_duet_script

    sections = parse_duet_script(
        "[VERSE_A]\nLine one\nLine two\n[VERSE_B]\nReply line\n[CHORUS_BOTH]\nSing together"
    )
    assert [(s.tag, s.speaker) for s in sections] == [
        ("VERSE_A", "host"),
        ("VERSE_B", "guest"),
        ("CHORUS_BOTH", "both"),
    ]
