"""Shared rig schema loader and strict license hygiene guards."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

RIG_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "configs" / "rig_schema.json"
MEL_CONFIG_PATH = Path(__file__).resolve().parents[1] / "configs" / "mel_frontend.json"

FORBIDDEN_COMPONENTS = (
    "audio2emotion",
    "a2e",
    "nvidia/audio2emotion",
    "audio_2_emotion",
)


class LicenseViolationError(RuntimeError):
    """Raised when code or config attempts to invoke a license-restricted model (e.g. Audio2Emotion)."""


def assert_license_permitted(identifier: str, *, context: str = "") -> None:
    lowered = identifier.lower()
    for banned in FORBIDDEN_COMPONENTS:
        if banned in lowered:
            detail = f" ({context})" if context else ""
            raise LicenseViolationError(
                f"Blocked license-restricted component '{identifier}'{detail}. "
                "Use explicit dataset emotion labels or an Apache-2.0 speech emotion classifier instead."
            )


@lru_cache(maxsize=1)
def load_rig_schema(path: str | None = None) -> dict[str, Any]:
    target = Path(path) if path else RIG_SCHEMA_PATH
    return json.loads(target.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_mel_config(path: str | None = None) -> dict[str, Any]:
    target = Path(path) if path else MEL_CONFIG_PATH
    return json.loads(target.read_text(encoding="utf-8"))
