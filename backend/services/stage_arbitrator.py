"""Turn-taking arbitrator and duet script parser for Multi-Twin Dyadic Stage & Time-Capsule debates."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

SpeakerSlot = Literal["host", "guest", "both"]

_DUET_TAG_RE = re.compile(r"^\[(VERSE_A|VERSE_B|CHORUS_BOTH)\]\s*", re.IGNORECASE)


@dataclass(frozen=True)
class DuetSection:
    speaker: SpeakerSlot
    tag: str
    lyrics: str


def parse_duet_script(script: str) -> list[DuetSection]:
    """Parse `[VERSE_A]`, `[VERSE_B]`, `[CHORUS_BOTH]` blocks for dual-RVC singing duets."""
    sections: list[DuetSection] = []
    cur_speaker: SpeakerSlot = "host"
    cur_tag = "VERSE_A"
    cur_lines: list[str] = []

    def _flush() -> None:
        text = "\n".join(line for line in cur_lines if line.strip()).strip()
        if text:
            sections.append(DuetSection(speaker=cur_speaker, tag=cur_tag, lyrics=text))

    for raw in (script or "").splitlines():
        m = _DUET_TAG_RE.match(raw.strip())
        if m:
            _flush()
            cur_lines = []
            cur_tag = m.group(1).upper()
            cur_speaker = (
                "host"
                if cur_tag == "VERSE_A"
                else ("guest" if cur_tag == "VERSE_B" else "both")
            )
            rest = raw.strip()[m.end() :].strip()
            if rest:
                cur_lines.append(rest)
        else:
            cur_lines.append(raw)
    _flush()
    return sections


@dataclass
class StageArbitrator:
    host_handle: str
    guest_handle: str
    turn_cap: int = 16
    turn_index: int = 0
    active_speaker: SpeakerSlot = "host"
    history: list[tuple[SpeakerSlot, str]] = field(default_factory=list)

    @property
    def stereo_pan(self) -> float:
        return -0.35 if self.active_speaker == "host" else (0.35 if self.active_speaker == "guest" else 0.0)

    def next_turn(self, last_utterance: str = "") -> dict[str, object]:
        if last_utterance.strip():
            self.history.append((self.active_speaker, last_utterance.strip()))
        if self.turn_index >= self.turn_cap:
            return {"done": True, "turn_index": self.turn_index, "reason": "turn_cap_reached"}
        speaker: SpeakerSlot = "host" if self.turn_index % 2 == 0 else "guest"
        self.active_speaker = speaker
        pan = -0.35 if speaker == "host" else 0.35
        handle = self.host_handle if speaker == "host" else self.guest_handle
        self.turn_index += 1
        return {
            "done": False,
            "turn_index": self.turn_index,
            "speaker": speaker,
            "handle": handle,
            "stereo_pan": pan,
            "listener_mode": "active_listening",
        }
