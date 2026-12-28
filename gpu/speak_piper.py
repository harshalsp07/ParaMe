"""Isolated GPL-3.0-or-later Piper CPU TTS service wrapping OHF-Voice/piper1-gpl.

Runs on Modal CPU containers (`cpu=2.0, memory=1024, scaledown_window=300`) with zero
GPU cost and strict process isolation from the proprietary backend/frontend and from
`gpu/speak_s1mini.py`. Communication happens solely over authenticated HTTP JSON.
"""

import base64
import json
import logging
import os
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from gpu.common import (
    MAX_TEXT_LEN,
    OPUS_MEDIA_TYPE,
    WEIGHTS_MOUNT_PATH,
    R2Client,
    encode_pcm_to_ogg_opus,
    make_internal_secret_dependency,
    piper_model_keys,
    soft_limit_pcm_float,
    validate_handle,
    validate_text,
    validate_version,
)

logger = logging.getLogger(__name__)

# Resolved via `git ls-remote https://github.com/OHF-Voice/piper1-gpl.git HEAD` on 2026-12-19.
PIPER_REPO_URL = "https://github.com/OHF-Voice/piper1-gpl.git"
PIPER_COMMIT_SHA = "cb32f9bd2cbb308aa01bb2c5503190654d22641d"
PIPER_LICENSE = "GPL-3.0-or-later"

PIPER_RESOURCE_CONFIG: dict[str, Any] = {
    "cpu": 2.0,
    "memory": 1024,
    "scaledown_window": 300,
}

DEFAULT_CACHE_DIR = Path("/tmp/parame-piper")
DEFAULT_MAX_CACHED_MODELS = 4

# Canonical Oculus viseme order matching `twin-core/src/timeline.rs::VISEME_NAMES`
# and `frontend/lib/twin/wasm-loader.ts::VISEME_NAMES`.
OCULUS_VISEMES = frozenset(
    {
        "sil",
        "PP",
        "FF",
        "TH",
        "DD",
        "kk",
        "CH",
        "SS",
        "nn",
        "RR",
        "aa",
        "E",
        "ih",
        "oh",
        "ou",
    }
)

# Multi-character affricates checked before single-character lookup.
_DIGRAPH_TO_VISEME: dict[str, str] = {
    "tʃ": "CH",
    "dʒ": "CH",
    "tɕ": "CH",
    "dʑ": "CH",
    "ʈʂ": "CH",
    "ɖʐ": "CH",
    "ts": "SS",
    "dz": "SS",
}

# Complete IPA class mapping onto the 15 Oculus OVRLipSync visemes.
IPA_TO_VISEME: dict[str, str] = {
    # Silence / pause / prosody / punctuation
    "": "sil",
    " ": "sil",
    "_": "sil",
    "^": "sil",
    "$": "sil",
    ".": "sil",
    ",": "sil",
    "!": "sil",
    "?": "sil",
    ";": "sil",
    ":": "sil",
    "-": "sil",
    "|": "sil",
    "‖": "sil",
    # Bilabials (PP)
    "p": "PP",
    "b": "PP",
    "m": "PP",
    "ɸ": "PP",
    "β": "PP",
    # Labiodentals (FF)
    "f": "FF",
    "v": "FF",
    "ʋ": "FF",
    "ɱ": "FF",
    # Dental fricatives (TH)
    "θ": "TH",
    "ð": "TH",
    # Alveolar / retroflex stops & laterals (DD)
    "t": "DD",
    "d": "DD",
    "l": "DD",
    "ɾ": "DD",
    "ɽ": "DD",
    "ʈ": "DD",
    "ɖ": "DD",
    "ɭ": "DD",
    "ɬ": "DD",
    "ɮ": "DD",
    # Velar / palatal / uvular / glottal stops & fricatives (kk)
    "k": "kk",
    "g": "kk",
    "ɡ": "kk",
    "q": "kk",
    "ɢ": "kk",
    "c": "kk",
    "ɟ": "kk",
    "x": "kk",
    "ɣ": "kk",
    "χ": "kk",
    "ʁ": "kk",
    "h": "kk",
    "ɦ": "kk",
    "ʔ": "kk",
    "ç": "kk",
    # Postalveolar affricates & fricatives (CH)
    "ʃ": "CH",
    "ʒ": "CH",
    "ɕ": "CH",
    "ʑ": "CH",
    "ʂ": "CH",
    "ʐ": "CH",
    "ʧ": "CH",
    "ʤ": "CH",
    # Alveolar sibilants & affricates (SS)
    "s": "SS",
    "z": "SS",
    "ʦ": "SS",
    "ʣ": "SS",
    # Nasals (nn)
    "n": "nn",
    "ŋ": "nn",
    "ɲ": "nn",
    "ɳ": "nn",
    "ɴ": "nn",
    # Rhotics (RR)
    "r": "RR",
    "ɹ": "RR",
    "ɻ": "RR",
    "ʀ": "RR",
    # Open / low vowels (aa)
    "a": "aa",
    "ɑ": "aa",
    "ɐ": "aa",
    "æ": "aa",
    "ʌ": "aa",
    # Mid vowels (E)
    "e": "E",
    "ɛ": "E",
    "ə": "E",
    "ɚ": "E",
    "ɜ": "E",
    "ɝ": "E",
    "œ": "E",
    "ø": "E",
    "ɘ": "E",
    "ɞ": "E",
    # Close-front vowels & palatal glide (ih)
    "i": "ih",
    "ɪ": "ih",
    "ɨ": "ih",
    "j": "ih",
    "y": "ih",
    "ʏ": "ih",
    # Rounded mid/back vowels (oh)
    "o": "oh",
    "ɔ": "oh",
    "ɒ": "oh",
    "ɤ": "oh",
    "ɵ": "oh",
    # Close-back rounded vowels & labiovelar glide (ou)
    "u": "ou",
    "ʊ": "ou",
    "w": "ou",
    "ɯ": "ou",
    "ʉ": "ou",
    "ʍ": "ou",
}

_MODIFIER_CHARS = frozenset(
    "ˈˌːˑʰʷʲʼ˞ˤˠˡⁿ\u0361\u035c"
)

_VOWEL_CHARS = frozenset("aɑɐæʌeɛəɚɜɝœøɘɞiɪɨyʏoɔɒɤɵuʊɯʉ")


class ModelNotFoundError(LookupError):
    """Raised when a requested Piper model version does not exist in R2."""


class ModelLoadError(RuntimeError):
    """Raised when a Piper model artifact is corrupt or fails to initialize."""


def _normalize_ipa(symbol: str) -> str:
    if not isinstance(symbol, str):
        return ""
    stripped = symbol.strip()
    if not stripped:
        return ""
    decomposed = unicodedata.normalize("NFD", stripped)
    cleaned = "".join(
        ch
        for ch in decomposed
        if ch not in _MODIFIER_CHARS and unicodedata.category(ch) != "Mn"
    )
    return unicodedata.normalize("NFC", cleaned)


def phoneme_to_viseme(symbol: str) -> str:
    """Map an IPA phoneme token to one of the 15 Oculus OVRLipSync visemes."""
    norm = _normalize_ipa(symbol)
    if not norm:
        return "sil"
    if norm in _DIGRAPH_TO_VISEME:
        return _DIGRAPH_TO_VISEME[norm]
    if norm in IPA_TO_VISEME:
        return IPA_TO_VISEME[norm]
    if len(norm) >= 2 and norm[:2] in _DIGRAPH_TO_VISEME:
        return _DIGRAPH_TO_VISEME[norm[:2]]
    first = norm[0]
    if first in IPA_TO_VISEME:
        return IPA_TO_VISEME[first]
    return "sil"


def _allocate_integer_ms(weights: Sequence[float], total_ms: int) -> list[int]:
    """Allocate ``total_ms`` across ``weights`` using largest-remainder rounding."""
    if not weights:
        return []
    safe_total = max(0, int(total_ms))
    clean_weights = [max(0.0, float(w)) for w in weights]
    weight_sum = sum(clean_weights)
    if weight_sum <= 0.0:
        clean_weights = [1.0] * len(weights)
        weight_sum = float(len(weights))

    exact = [w / weight_sum * safe_total for w in clean_weights]
    floors = [int(x) for x in exact]
    remainder = safe_total - sum(floors)
    if remainder > 0:
        order = sorted(range(len(exact)), key=lambda i: exact[i] - floors[i], reverse=True)
        for idx in order[:remainder]:
            floors[idx] += 1
    return floors


def _fallback_weight(symbol: str) -> float:
    norm = _normalize_ipa(symbol)
    if not norm or phoneme_to_viseme(norm) == "sil":
        return 0.6
    if any(ch in _VOWEL_CHARS for ch in norm):
        return 1.6
    return 1.0


def extract_phoneme_timings(
    phonemes: Sequence[str],
    durations_samples: Sequence[int | float] | None,
    *,
    sample_rate: int,
    total_duration_ms: int,
) -> list[dict[str, Any]]:
    """Convert Piper phoneme tokens and exact (or fallback) durations to viseme timings.

    When ``durations_samples`` matches ``len(phonemes)`` and contains positive mass
    (from Piper ONNX duration tensors / espeak alignment), timings reflect exact
    relative durations scaled to ``total_duration_ms``. Otherwise falls back to
    deterministic class-weighted allocation so lip-sync remains monotonic and exact
    to ``total_duration_ms``.
    """
    if not phonemes:
        return []
    if isinstance(sample_rate, bool) or sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if isinstance(total_duration_ms, bool) or total_duration_ms < 0:
        raise ValueError("total_duration_ms must be a non-negative integer")

    safe_total = int(total_duration_ms)
    if safe_total <= 0:
        return []

    weights: list[float] | None = None
    if durations_samples is not None and len(durations_samples) == len(phonemes):
        sample_weights = [max(0.0, float(d)) for d in durations_samples]
        if sum(sample_weights) > 0.0:
            weights = sample_weights

    if weights is None:
        weights = [_fallback_weight(p) for p in phonemes]

    durations_ms = _allocate_integer_ms(weights, safe_total)

    # twin-core::ExpressionTimeline::load_phonemes_json rejects dur_ms <= 0.
    # When total_duration_ms >= len(phonemes), promote any 0 ms entries to 1 ms by
    # borrowing 1 ms from the longest entries so the total stays exact.
    if safe_total >= len(durations_ms):
        zero_indices = [i for i, d in enumerate(durations_ms) if d <= 0]
        if zero_indices:
            donors = sorted(
                (i for i, d in enumerate(durations_ms) if d > 1),
                key=lambda i: durations_ms[i],
                reverse=True,
            )
            donor_cursor = 0
            for z_idx in zero_indices:
                while donor_cursor < len(donors) and durations_ms[donors[donor_cursor]] <= 1:
                    donor_cursor += 1
                if donor_cursor >= len(donors):
                    break
                durations_ms[donors[donor_cursor]] -= 1
                durations_ms[z_idx] = 1
                if durations_ms[donors[donor_cursor]] <= 1:
                    donor_cursor += 1

    cursor_ms = 0
    timings: list[dict[str, Any]] = []
    for symbol, dur_ms in zip(phonemes, durations_ms):
        if dur_ms <= 0:
            continue
        timings.append(
            {
                "t_ms": cursor_ms,
                "dur_ms": dur_ms,
                "viseme": phoneme_to_viseme(symbol),
            }
        )
        cursor_ms += dur_ms
    return timings


def validate_piper_response(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate the `/synth` JSON response contract consumed by `backend/services/tts.py`."""
    if not isinstance(payload, dict):
        raise ValueError("Piper response must be a JSON object")
    required = {"audio_b64", "media_type", "phonemes", "duration_ms"}
    missing = required - set(payload.keys())
    if missing:
        raise ValueError(f"Piper response missing required fields: {sorted(missing)}")

    audio_b64 = payload["audio_b64"]
    if not isinstance(audio_b64, str) or not audio_b64:
        raise ValueError("audio_b64 must be a non-empty string")
    try:
        decoded = base64.b64decode(audio_b64, validate=True)
    except ValueError as exc:
        raise ValueError("audio_b64 is not valid base64") from exc
    if not decoded:
        raise ValueError("audio_b64 decoded to empty bytes")

    media_type = payload["media_type"]
    if not isinstance(media_type, str) or not media_type.strip():
        raise ValueError("media_type must be a non-empty string")

    duration_ms = payload["duration_ms"]
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms < 0:
        raise ValueError("duration_ms must be a non-negative integer")

    phonemes = payload["phonemes"]
    if not isinstance(phonemes, list):
        raise ValueError("phonemes must be a list")
    for idx, item in enumerate(phonemes):
        if not isinstance(item, dict):
            raise ValueError(f"phonemes[{idx}] must be an object")
        t_ms = item.get("t_ms")
        dur_ms = item.get("dur_ms")
        viseme = item.get("viseme")
        if isinstance(t_ms, bool) or not isinstance(t_ms, int) or t_ms < 0:
            raise ValueError(f"phonemes[{idx}].t_ms must be a non-negative integer")
        if isinstance(dur_ms, bool) or not isinstance(dur_ms, int) or dur_ms <= 0:
            raise ValueError(f"phonemes[{idx}].dur_ms must be a positive integer")
        if viseme not in OCULUS_VISEMES:
            raise ValueError(f"phonemes[{idx}].viseme {viseme!r} is not a valid Oculus viseme")

    return payload


def _default_model_loader(
    onnx_path: Path,
    config: dict[str, Any],
    handle: str,
    version: int,
) -> dict[str, Any]:
    """Load a Piper ONNX voice from disk using `piper_tts` (OHF-Voice/piper1-gpl)."""
    from piper_tts import PiperVoice  # type: ignore[import-not-found]

    config_path = onnx_path.with_suffix(".onnx.json")
    voice = PiperVoice.load(str(onnx_path), config_path=str(config_path), use_cuda=False)
    sample_rate = int(config["audio"]["sample_rate"])
    return {
        "voice": voice,
        "config": config,
        "sample_rate": sample_rate,
        "handle": handle,
        "version": version,
    }


def _default_synth_backend(
    entry: dict[str, Any],
    clean_text: str,
) -> tuple[bytes, str, list[str], list[int | float] | None, int, int]:
    """Run Piper CPU synthesis, capture phonemes (+ durations if exposed), encode Opus."""
    voice = entry["voice"]
    sample_rate = int(entry["sample_rate"])
    phonemes: list[str] = []
    durations: list[int | float] | None = None

    if hasattr(voice, "phonemize"):
        phoneme_rows = voice.phonemize(clean_text)
        for row in phoneme_rows:
            phonemes.extend(str(sym) for sym in row)

    pcm_chunks: list[bytes] = []
    syn_config = None
    try:
        from piper_tts import SynthesisConfig  # type: ignore[import-not-found]

        noise_scale = float(os.environ.get("PIPER_NOISE_SCALE", "0.55"))
        noise_w_scale = float(os.environ.get("PIPER_NOISE_W_SCALE", "0.65"))
        syn_config = SynthesisConfig(noise_scale=noise_scale, noise_w_scale=noise_w_scale)
    except Exception:
        syn_config = None

    # Prefer Piper's synthesize() stream when available (piper1-gpl yields AudioChunk objects).
    if hasattr(voice, "synthesize"):
        synth_iter = (
            voice.synthesize(clean_text, syn_config=syn_config)
            if syn_config is not None
            else voice.synthesize(clean_text)
        )
        for chunk in synth_iter:
            raw = getattr(chunk, "audio_int16_bytes", None)
            if raw is None and isinstance(chunk, (bytes, bytearray)):
                raw = bytes(chunk)
            if raw:
                pcm_chunks.append(raw)
            chunk_durs = getattr(chunk, "phoneme_durations", None)
            if chunk_durs is not None:
                if durations is None:
                    durations = []
                durations.extend(float(d) for d in chunk_durs)
    elif hasattr(voice, "synthesize_stream_raw"):
        pcm_chunks.extend(voice.synthesize_stream_raw(clean_text))
    else:
        raise RuntimeError("Piper voice exposes neither synthesize nor synthesize_stream_raw")

    pcm_bytes = b"".join(pcm_chunks)
    if not pcm_bytes:
        raise RuntimeError("Piper produced empty audio")

    # Apply -1 dBTP soft limiter so hot Piper peaks never hard-clip during Opus encoding.
    try:
        import numpy as np  # type: ignore[import-not-found]

        arr = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
        limited = soft_limit_pcm_float(arr)
        pcm_bytes = np.clip(np.rint(limited * 32767.0), -32767, 32767).astype("<i2").tobytes()
    except ImportError:
        pass

    total_samples = len(pcm_bytes) // 2
    duration_ms = max(0, int(round(total_samples / sample_rate * 1000.0)))
    opus_bytes = encode_pcm_to_ogg_opus(pcm_bytes, sample_rate=sample_rate, channels=1)
    return opus_bytes, OPUS_MEDIA_TYPE, phonemes, durations, sample_rate, duration_ms


ModelLoader = Callable[[Path, dict[str, Any], str, int], Any]
PiperSynthBackend = Callable[
    [Any, str],
    tuple[bytes, str, Sequence[str], Sequence[int | float] | None, int, int],
]


class PiperModelCache:
    """Bounded LRU cache of Piper ONNX models keyed by ``(handle, version)``."""

    def __init__(
        self,
        *,
        r2: R2Client | None = None,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        model_loader: ModelLoader | None = None,
        max_models: int = DEFAULT_MAX_CACHED_MODELS,
    ) -> None:
        self._r2 = r2 or R2Client()
        self._cache_dir = Path(cache_dir)
        self._model_loader = model_loader or _default_model_loader
        self._max_models = max(1, int(max_models))
        self._entries: OrderedDict[tuple[str, int], Any] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, handle: str, version: int) -> Any:
        clean_handle = validate_handle(handle)
        clean_version = validate_version(version)
        key = (clean_handle, clean_version)
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]

        onnx_key, cfg_key = piper_model_keys(clean_handle, clean_version)
        local_dir = self._cache_dir / clean_handle / f"v{clean_version}"
        onnx_path = local_dir / "model.onnx"
        cfg_path = local_dir / "model.onnx.json"

        try:
            has_onnx = self._r2.download_file(self._r2.private_bucket, onnx_key, onnx_path)
            has_cfg = self._r2.download_file(self._r2.private_bucket, cfg_key, cfg_path)
        except Exception as exc:
            logger.warning(
                "Piper R2 download failed handle=%s version=%d: %s",
                clean_handle,
                clean_version,
                type(exc).__name__,
            )
            raise ModelLoadError("Failed to download Piper model") from exc

        if not has_onnx or not has_cfg:
            raise ModelNotFoundError("Piper model not found")

        if onnx_path.stat().st_size == 0:
            raise ModelLoadError("Piper model file is empty")

        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ModelLoadError("Piper model config is invalid JSON") from exc

        if not isinstance(cfg, dict) or not isinstance(cfg.get("audio"), dict):
            raise ModelLoadError("Piper model config missing audio section")
        sample_rate = cfg["audio"].get("sample_rate")
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, (int, float)) or sample_rate <= 0:
            raise ModelLoadError("Piper model config has invalid sample_rate")

        try:
            entry = self._model_loader(onnx_path, cfg, clean_handle, clean_version)
        except ModelLoadError:
            raise
        except Exception as exc:
            logger.warning(
                "Piper model load failed handle=%s version=%d: %s",
                clean_handle,
                clean_version,
                type(exc).__name__,
            )
            raise ModelLoadError("Failed to load Piper model") from exc

        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_models:
                self._entries.popitem(last=False)
        return entry


class PiperService:
    """High-level Piper CPU synthesis service with `(handle, version)` caching."""

    def __init__(
        self,
        *,
        model_cache: PiperModelCache | None = None,
        synth_backend: PiperSynthBackend | None = None,
        cold_ms: int = 0,
    ) -> None:
        self._model_cache = model_cache or PiperModelCache()
        self._synth_backend = synth_backend or _default_synth_backend
        self.cold_ms = max(0, int(cold_ms))
        self.is_ready = True

    def warm(self, handle: str | None = None, version: int | None = None) -> dict[str, Any]:
        if handle is not None and version is not None:
            self._model_cache.get(handle, version)
        return {"ready": self.is_ready, "cold_ms": self.cold_ms}

    def synthesize(self, handle: str, version: int, raw_text: str) -> dict[str, Any]:
        clean_handle = validate_handle(handle)
        clean_version = validate_version(version)
        clean_text = validate_text(raw_text, max_len=MAX_TEXT_LEN)

        entry = self._model_cache.get(clean_handle, clean_version)
        (
            audio_bytes,
            media_type,
            phonemes,
            durations,
            sample_rate,
            duration_ms,
        ) = self._synth_backend(entry, clean_text)

        timings = extract_phoneme_timings(
            phonemes,
            durations,
            sample_rate=sample_rate,
            total_duration_ms=duration_ms,
        )
        payload = {
            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
            "media_type": media_type or OPUS_MEDIA_TYPE,
            "phonemes": timings,
            "duration_ms": int(duration_ms),
        }
        return validate_piper_response(payload)


def create_piper_app(service: PiperService | None = None):
    """Build the FastAPI ASGI app exposing `/synth`, `/warm`, and `/health`."""
    from fastapi import Depends, FastAPI, HTTPException
    from pydantic import BaseModel, Field, field_validator

    svc = service or PiperService()
    require_secret = make_internal_secret_dependency()

    class SynthRequest(BaseModel):
        handle: str
        version: int
        text: str = Field(..., min_length=1, max_length=MAX_TEXT_LEN)

        @field_validator("handle", mode="before")
        @classmethod
        def _check_handle(cls, value: Any) -> str:
            return validate_handle(value)

        @field_validator("version", mode="before")
        @classmethod
        def _check_version(cls, value: Any) -> int:
            return validate_version(value)

        @field_validator("text", mode="before")
        @classmethod
        def _check_text(cls, value: Any) -> str:
            return validate_text(value, max_len=MAX_TEXT_LEN)

    class WarmRequest(BaseModel):
        handle: str | None = None
        version: int | None = None

        @field_validator("handle", mode="before")
        @classmethod
        def _check_handle(cls, value: Any) -> str | None:
            return None if value is None else validate_handle(value)

        @field_validator("version", mode="before")
        @classmethod
        def _check_version(cls, value: Any) -> int | None:
            return None if value is None else validate_version(value)

    app = FastAPI(title="ParaMe Piper CPU TTS (GPL-3.0 Isolated)")

    @app.get("/health", dependencies=[Depends(require_secret)])
    def health() -> dict[str, Any]:
        return {"ok": svc.is_ready, "ready": svc.is_ready, "cold_ms": svc.cold_ms}

    @app.post("/warm", dependencies=[Depends(require_secret)])
    def warm(req: WarmRequest | None = None) -> dict[str, Any]:
        body = req or WarmRequest()
        try:
            return svc.warm(handle=body.handle, version=body.version)
        except ModelNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Piper model not found") from exc
        except ModelLoadError as exc:
            raise HTTPException(status_code=502, detail="Failed to load Piper model") from exc

    @app.post("/synth", dependencies=[Depends(require_secret)])
    def synth(req: SynthRequest) -> dict[str, Any]:
        try:
            return svc.synthesize(req.handle, req.version, req.text)
        except ModelNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Piper model not found") from exc
        except ModelLoadError as exc:
            raise HTTPException(status_code=502, detail="Failed to load Piper model") from exc
        except Exception as exc:
            logger.warning("Piper synth error: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Piper synthesis failed") from exc

    return app


def build_piper_image(modal_mod: Any):
    """Build the isolated Modal CPU container image for `OHF-Voice/piper1-gpl`."""
    return (
        modal_mod.Image.debian_slim(python_version="3.11")
        .apt_install("git", "ffmpeg", "espeak-ng")
        .run_commands(
            f"git clone {PIPER_REPO_URL} /opt/piper1-gpl",
            f"git -C /opt/piper1-gpl checkout {PIPER_COMMIT_SHA}",
            "pip install --no-cache-dir /opt/piper1-gpl onnxruntime fastapi boto3 httpx pydantic",
            "python -c \"from piper_tts import PiperVoice; print('PIPER_TTS_OK')\"",
        )
        .add_local_python_source("gpu")
    )


def register_piper_modal_cls(app: Any, modal_mod: Any, weights_volume: Any, secret: Any):
    """Register the standalone GPL-3.0 Piper CPU class on the given Modal App."""
    image = build_piper_image(modal_mod)

    @app.cls(
        image=image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[secret],
        **PIPER_RESOURCE_CONFIG,
    )
    class PiperCPU:
        @modal_mod.enter()
        def start(self) -> None:
            t0 = time.monotonic()
            cache_dir = Path(os.environ.get("PIPER_CACHE_DIR", str(DEFAULT_CACHE_DIR)))
            self._service = PiperService(
                model_cache=PiperModelCache(cache_dir=cache_dir),
                cold_ms=0,
            )
            self._service.cold_ms = int(round((time.monotonic() - t0) * 1000.0))

        @modal_mod.asgi_app()
        def api(self):
            return create_piper_app(self._service)

    return PiperCPU
