"""Modal L4 zero-shot voice cloning endpoint wrapping fishaudio/fish-speech (OpenAudio S1-mini).

License note: `OpenAudio S1-mini` (0.5B distilled) is covered by the Fish Audio
Community / Research License (personal / non-commercial digital twin use only).
For commercial SaaS, switch `VOICE_T1_PROVIDER=fish_api`. See `gpu/THIRD_PARTY.md`.
"""

import base64
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from gpu.common import (
    MAX_TEXT_LEN,
    OPUS_MEDIA_TYPE,
    WEIGHTS_MOUNT_PATH,
    R2Client,
    encode_pcm_to_ogg_opus,
    soft_limit_pcm_float,
    make_internal_secret_dependency,
    s1mini_ref_keys,
    validate_handle,
    validate_text,
    validate_version,
)

logger = logging.getLogger(__name__)

# Resolved via `git ls-remote https://github.com/fishaudio/fish-speech.git HEAD` on 2026-12-19.
FISH_SPEECH_REPO_URL = "https://github.com/fishaudio/fish-speech.git"
FISH_SPEECH_COMMIT_SHA = "0f8a12e8a651062fdee9c33a894bdccd3a8513f1"
S1MINI_MODEL_ID = "fishaudio/openaudio-s1-mini"
S1MINI_SENTINEL_FILE = "codec.pth"
FISH_SPEECH_LICENSE = "Fish Audio Community / Research License"

S1MINI_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": ["L4", "A10G"],
    "scaledown_window": 300,
}

DEFAULT_MAX_CACHED_REFS = 8
DEFAULT_REF_COUNT = 3


class ReferenceNotFoundError(LookupError):
    """Raised when a persona has no valid reference audio clips in R2."""


class ReferenceLoadError(RuntimeError):
    """Raised when loading reference audio from R2 fails unexpectedly."""


@dataclass(frozen=True)
class ReferenceClip:
    index: int
    wav_bytes: bytes
    transcript: str


def _looks_like_wav(data: bytes) -> bool:
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


class ReferenceCache:
    """Bounded LRU cache of persona ref_{1..3}.wav clips + transcripts keyed by `(handle, version)`."""

    def __init__(
        self,
        *,
        r2: R2Client | None = None,
        ref_count: int = DEFAULT_REF_COUNT,
        max_entries: int = DEFAULT_MAX_CACHED_REFS,
    ) -> None:
        self._r2 = r2 or R2Client()
        self._ref_count = ref_count
        self._max_entries = max(1, int(max_entries))
        self._entries: OrderedDict[tuple[str, int], tuple[ReferenceClip, ...]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, handle: str, version: int) -> tuple[ReferenceClip, ...]:
        clean_handle = validate_handle(handle)
        clean_version = validate_version(version)
        cache_key = (clean_handle, clean_version)
        with self._lock:
            if cache_key in self._entries:
                self._entries.move_to_end(cache_key)
                return self._entries[cache_key]

        key_pairs = s1mini_ref_keys(clean_handle, count=self._ref_count)
        clips: list[ReferenceClip] = []
        try:
            for idx, (wav_key, txt_key) in enumerate(key_pairs, start=1):
                wav_bytes = self._r2.get_bytes(self._r2.private_bucket, wav_key)
                if wav_bytes is None:
                    continue
                if not _looks_like_wav(wav_bytes):
                    logger.warning(
                        "Skipping corrupt ref WAV handle=%s idx=%d",
                        clean_handle,
                        idx,
                    )
                    continue
                txt_bytes = self._r2.get_bytes(self._r2.private_bucket, txt_key)
                transcript = (
                    txt_bytes.decode("utf-8", errors="replace").strip()
                    if txt_bytes
                    else ""
                )
                clips.append(ReferenceClip(index=idx, wav_bytes=wav_bytes, transcript=transcript))
        except Exception as exc:
            logger.warning(
                "S1-mini R2 ref fetch failed handle=%s version=%d: %s",
                clean_handle,
                clean_version,
                type(exc).__name__,
            )
            raise ReferenceLoadError("Failed to fetch reference audio") from exc

        if not clips:
            raise ReferenceNotFoundError("Reference audio not found")

        result = tuple(clips)
        with self._lock:
            self._entries[cache_key] = result
            self._entries.move_to_end(cache_key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return result


SynthBackend = Callable[[Sequence[ReferenceClip], str], tuple[bytes, str, int]]


def _load_s1mini_model(model_dir: str, *, volume: Any | None = None) -> Any:
    """Download/load OpenAudio S1-mini weights onto the shared `/weights` Modal Volume."""
    from pathlib import Path

    from huggingface_hub import snapshot_download  # type: ignore[import-not-found]

    target_dir = Path(model_dir)
    sentinel_path = target_dir / S1MINI_SENTINEL_FILE
    if not (sentinel_path.is_file() and sentinel_path.stat().st_size > 0):
        repo_id = os.environ.get("S1MINI_MODEL_ID", S1MINI_MODEL_ID).strip() or S1MINI_MODEL_ID
        target_dir.mkdir(parents=True, exist_ok=True)
        snapshot_download(repo_id=repo_id, local_dir=str(target_dir))
        if not (sentinel_path.is_file() and sentinel_path.stat().st_size > 0):
            raise RuntimeError(
                f"OpenAudio S1-mini download incomplete: missing {S1MINI_SENTINEL_FILE}"
            )
        if volume is not None:
            volume.commit()

    # Lazy import inside GPU container built from FISH_SPEECH_COMMIT_SHA.
    from fish_speech.inference_engine import TTSInferenceEngine  # type: ignore[import-not-found]
    from fish_speech.models.dac.inference import load_model as load_decoder_model  # type: ignore[import-not-found]
    from fish_speech.models.text2semantic.inference import launch_thread_safe_queue  # type: ignore[import-not-found]

    llama_queue = launch_thread_safe_queue(
        checkpoint_path=target_dir,
        device="cuda",
        precision="bfloat16",
        compile=False,
    )
    decoder_model = load_decoder_model(
        config_name="modded_dac_vq",
        checkpoint_path=sentinel_path,
        device="cuda",
    )
    return TTSInferenceEngine(
        llama_queue=llama_queue,
        decoder_model=decoder_model,
        precision="bfloat16",
        compile=False,
    )


def normalize_waveform_to_pcm_int16(
    waveform: Any,
    *,
    np_mod: Any | None = None,
) -> tuple[bytes, int]:
    """Validate waveform shape/dtype, downmix to mono 1D float32 in [-1, 1], and encode PCM int16."""
    np = np_mod if np_mod is not None else __import__("numpy")
    arr = np.asarray(waveform)
    if arr.size == 0:
        raise ValueError("Waveform must be non-empty")
    if arr.ndim == 0 or arr.ndim > 2:
        raise ValueError(f"Unsupported waveform shape: {arr.shape}")

    dtype = arr.dtype
    dtype_name = str(dtype)
    if dtype == np.int16 or dtype_name == "int16":
        floats = arr.astype(np.float32) / 32768.0
    elif dtype == np.int32 or dtype_name == "int32":
        floats = arr.astype(np.float32) / 2147483648.0
    elif dtype == np.uint8 or dtype_name == "uint8":
        floats = (arr.astype(np.float32) - 128.0) / 128.0
    elif dtype == np.int8 or dtype_name == "int8":
        floats = arr.astype(np.float32) / 128.0
    elif getattr(dtype, "kind", "") == "f" or dtype_name in ("float16", "float32", "float64", "bfloat16"):
        floats = arr.astype(np.float32)
    else:
        raise ValueError(f"Unsupported waveform dtype: {dtype}")

    if floats.ndim == 2:
        rows, cols = floats.shape
        if rows == 1:
            mono = floats[0]
        elif cols == 1:
            mono = floats[:, 0]
        elif rows <= 8 and rows < cols:
            mono = np.mean(floats, axis=0)
        elif cols <= 8 and cols < rows:
            mono = np.mean(floats, axis=1)
        else:
            raise ValueError(f"Unsupported waveform shape: {arr.shape}")
    else:
        mono = floats

    limited = soft_limit_pcm_float(mono)
    if not hasattr(limited, "astype"):
        limited = np.asarray(limited)
    pcm_int16 = (limited * 32767.0).astype(np.int16).tobytes()
    return pcm_int16, int(limited.shape[0])


def _run_fish_speech_backend(
    engine: Any,
    refs: Sequence[ReferenceClip],
    clean_text: str,
) -> tuple[bytes, str, int]:
    """Run Fish Speech zero-shot inference and encode output PCM to Ogg/Opus."""
    import numpy as np  # type: ignore[import-not-found]
    from fish_speech.utils.schema import ServeReferenceAudio, ServeTTSRequest  # type: ignore[import-not-found]

    request = ServeTTSRequest(
        text=clean_text,
        references=[
            ServeReferenceAudio(audio=clip.wav_bytes, text=clip.transcript)
            for clip in refs
        ],
        format="wav",
        normalize=True,
    )
    sample_rate = 0
    audio_chunks: list[Any] = []
    for result in engine.inference(request):
        code = getattr(result, "code", None)
        if code == "final" and getattr(result, "audio", None) is not None:
            sample_rate, arr = result.audio
            audio_chunks.append(arr)
        elif code == "error":
            raise RuntimeError("OpenAudio S1-mini inference failed")

    if not audio_chunks or sample_rate <= 0:
        raise RuntimeError("OpenAudio S1-mini produced empty audio")

    pcm_parts: list[bytes] = []
    total_samples = 0
    for chunk in audio_chunks:
        chunk_pcm, chunk_samples = normalize_waveform_to_pcm_int16(chunk, np_mod=np)
        pcm_parts.append(chunk_pcm)
        total_samples += chunk_samples

    pcm_int16 = b"".join(pcm_parts)
    duration_ms = max(0, int(round(total_samples / sample_rate * 1000.0)))
    opus_bytes = encode_pcm_to_ogg_opus(pcm_int16, sample_rate=int(sample_rate), channels=1)
    return opus_bytes, OPUS_MEDIA_TYPE, duration_ms


class S1MiniService:
    """Zero-shot voice cloning service backed by OpenAudio S1-mini."""

    def __init__(
        self,
        *,
        ref_cache: ReferenceCache | None = None,
        synth_backend: SynthBackend | None = None,
        ready: bool = False,
        cold_ms: int = 0,
    ) -> None:
        self._ref_cache = ref_cache or ReferenceCache()
        self._synth_backend = synth_backend
        self.is_ready = bool(ready)
        self.cold_ms = max(0, int(cold_ms))

    def warm(self, handle: str | None = None, version: int | None = None) -> dict[str, Any]:
        if handle is not None and version is not None:
            self._ref_cache.get(handle, version)
        return {"ready": self.is_ready, "cold_ms": self.cold_ms}

    def synthesize(self, handle: str, version: int, raw_text: str) -> dict[str, Any]:
        clean_handle = validate_handle(handle)
        clean_version = validate_version(version)
        clean_text = validate_text(raw_text, max_len=MAX_TEXT_LEN)

        if not self.is_ready or self._synth_backend is None:
            raise RuntimeError("OpenAudio S1-mini model is not loaded")

        refs = self._ref_cache.get(clean_handle, clean_version)
        audio_bytes, media_type, duration_ms = self._synth_backend(refs, clean_text)
        if not audio_bytes:
            raise RuntimeError("OpenAudio S1-mini returned empty audio")
        return {
            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
            "media_type": media_type or OPUS_MEDIA_TYPE,
            "duration_ms": int(duration_ms),
        }


def create_s1mini_app(service: S1MiniService | None = None):
    """Build the FastAPI ASGI app exposing authenticated `/synth`, `/warm`, and `/health`."""
    from fastapi import Depends, FastAPI, HTTPException
    from pydantic import BaseModel, Field, field_validator

    svc = service or S1MiniService()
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

    app = FastAPI(title="ParaMe OpenAudio S1-mini TTS (L4)")

    @app.get("/health", dependencies=[Depends(require_secret)])
    def health() -> dict[str, Any]:
        return {"ok": svc.is_ready, "ready": svc.is_ready, "cold_ms": svc.cold_ms}

    @app.post("/warm", dependencies=[Depends(require_secret)])
    def warm(req: WarmRequest | None = None) -> dict[str, Any]:
        body = req or WarmRequest()
        try:
            return svc.warm(handle=body.handle, version=body.version)
        except ReferenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Reference audio not found") from exc
        except ReferenceLoadError as exc:
            raise HTTPException(status_code=502, detail="Failed to load reference audio") from exc

    @app.post("/synth", dependencies=[Depends(require_secret)])
    def synth(req: SynthRequest) -> dict[str, Any]:
        try:
            return svc.synthesize(req.handle, req.version, req.text)
        except ReferenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Reference audio not found") from exc
        except ReferenceLoadError as exc:
            raise HTTPException(status_code=502, detail="Failed to load reference audio") from exc
        except Exception as exc:
            logger.warning("S1-mini synth error: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="S1-mini synthesis failed") from exc

    return app


def build_s1mini_image(modal_mod: Any):
    """Build the Modal L4 container image cloning `fishaudio/fish-speech` at pinned SHA."""
    return (
        modal_mod.Image.debian_slim(python_version="3.11")
        .apt_install("git", "ffmpeg", "libsndfile1", "build-essential", "portaudio19-dev")
        .run_commands(
            f"git clone {FISH_SPEECH_REPO_URL} /opt/fish-speech",
            f"git -C /opt/fish-speech checkout {FISH_SPEECH_COMMIT_SHA}",
            "pip install --no-cache-dir -e /opt/fish-speech fastapi boto3 httpx pydantic huggingface_hub",
        )
        .add_local_python_source("gpu")
    )


def register_s1mini_modal_cls(app: Any, modal_mod: Any, weights_volume: Any, secret: Any):
    """Register the OpenAudio S1-mini L4 class on the given Modal App."""
    image = build_s1mini_image(modal_mod)

    @app.cls(
        image=image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[secret],
        **S1MINI_RESOURCE_CONFIG,
    )
    class S1MiniL4:
        @modal_mod.enter()
        def start(self) -> None:
            t0 = time.monotonic()
            model_dir = os.environ.get(
                "FISH_SPEECH_MODEL_DIR",
                f"{WEIGHTS_MOUNT_PATH}/openaudio-s1-mini",
            )
            engine = _load_s1mini_model(model_dir, volume=weights_volume)
            cold_ms = int(round((time.monotonic() - t0) * 1000.0))
            self._service = S1MiniService(
                ref_cache=ReferenceCache(),
                synth_backend=lambda refs, text: _run_fish_speech_backend(engine, refs, text),
                ready=True,
                cold_ms=cold_ms,
            )

        @modal_mod.asgi_app()
        def api(self):
            return create_s1mini_app(self._service)

    return S1MiniL4
