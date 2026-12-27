"""Standardized 6-D emotion mapping from corpus labels or Apache-2.0 SER (never Audio2Emotion)."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from ml.data_factory.contracts import assert_license_permitted

logger = logging.getLogger(__name__)

# Canonical 6-D order matching ml/configs/rig_schema.json
EMOTION_LABELS = ("neutral", "happy", "sad", "angry", "surprised", "empathetic")
EMOTION_TO_IDX = {name: i for i, name in enumerate(EMOTION_LABELS)}

# Exhaustive mapping for Expresso, MEAD, RAVDESS, SUPERB-ER, and common corpora labels.
LABEL_ALIAS_MAP: dict[str, tuple[str, float]] = {
    "neutral": ("neutral", 1.0),
    "neu": ("neutral", 1.0),
    "default": ("neutral", 1.0),
    "read": ("neutral", 1.0),
    "calm": ("empathetic", 0.7),
    "happy": ("happy", 1.0),
    "hap": ("happy", 1.0),
    "joy": ("happy", 1.0),
    "laughing": ("happy", 1.0),
    "laugh": ("happy", 1.0),
    "excited": ("happy", 0.85),
    "sad": ("sad", 1.0),
    "sadness": ("sad", 1.0),
    "angry": ("angry", 1.0),
    "ang": ("angry", 1.0),
    "anger": ("angry", 1.0),
    "contempt": ("angry", 0.65),
    "disgust": ("angry", 0.6),
    "surprised": ("surprised", 1.0),
    "surprise": ("surprised", 1.0),
    "fear": ("surprised", 0.75),
    "fearful": ("surprised", 0.75),
    "confused": ("empathetic", 0.8),
    "curious": ("empathetic", 0.9),
    "empathetic": ("empathetic", 1.0),
    "sympathetic": ("empathetic", 1.0),
    "whisper": ("empathetic", 0.6),
    "enunciated": ("neutral", 0.8),
}

# RAVDESS filename code (3rd hyphen field): 01..08
RAVDESS_CODE_MAP: dict[str, str] = {
    "01": "neutral",
    "02": "calm",
    "03": "happy",
    "04": "sad",
    "05": "angry",
    "06": "fearful",
    "07": "disgust",
    "08": "surprised",
}


def map_emotion_label(raw_label: str | None) -> np.ndarray:
    """Map a raw corpus emotion string into a normalized 6-D float32 probability vector."""
    vec = np.zeros(len(EMOTION_LABELS), dtype=np.float32)
    if not raw_label:
        vec[EMOTION_TO_IDX["neutral"]] = 1.0
        return vec
    key = raw_label.strip().lower().replace("-", "_").replace(" ", "_")
    target, weight = LABEL_ALIAS_MAP.get(key, ("neutral", 1.0))
    vec[EMOTION_TO_IDX[target]] = float(weight)
    if weight < 1.0:
        vec[EMOTION_TO_IDX["neutral"]] += float(1.0 - weight)
    total = float(np.sum(vec))
    return vec / max(total, 1e-6)


def parse_ravdess_emotion(filename: str) -> str:
    stem = filename.rsplit("/", 1)[-1].split(".", 1)[0]
    parts = stem.split("-")
    if len(parts) >= 3 and parts[2] in RAVDESS_CODE_MAP:
        return RAVDESS_CODE_MAP[parts[2]]
    return "neutral"


class Apache2EmotionClassifier:
    """Optional HuggingFace speech-emotion classifier wrapper (strictly blocks Audio2Emotion)."""

    def __init__(self, model_id: str = "superb/wav2vec2-base-superb-er", device: str = "cpu") -> None:
        assert_license_permitted(model_id, context="emotion_classifier")
        self.model_id = model_id
        self.device = device
        self._pipe: Any = None

    def _load(self) -> None:
        if self._pipe is not None:
            return
        from transformers import pipeline  # type: ignore[import-not-found]

        device_idx = 0 if self.device.startswith("cuda") else -1
        self._pipe = pipeline(
            "audio-classification",
            model=self.model_id,
            device=device_idx,
            top_k=None,
        )

    def predict(self, audio_16k: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        self._load()
        outputs = self._pipe({"raw": np.asarray(audio_16k, dtype=np.float32), "sampling_rate": sample_rate})
        vec = np.zeros(len(EMOTION_LABELS), dtype=np.float32)
        for item in outputs:
            label_vec = map_emotion_label(str(item.get("label", "neutral")))
            vec += float(item.get("score", 0.0)) * label_vec
        s = float(np.sum(vec))
        if s <= 1e-6:
            vec[EMOTION_TO_IDX["neutral"]] = 1.0
            return vec
        return vec / s
