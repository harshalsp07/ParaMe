"""Apache-2.0 Qwen3-TTS Modal L4 streaming service with residual-add AudioSeal 0.2 watermarking."""

import base64
import logging
import os
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from gpu.common import (
    MAX_TEXT_LEN,
    OPUS_MEDIA_TYPE,
    WEIGHTS_MOUNT_PATH,
    encode_pcm_to_ogg_opus,
    make_internal_secret_dependency,
    soft_limit_pcm_float,
    validate_handle,
    validate_text,
    validate_version,
)
from gpu.speak_s1mini import (
    ReferenceCache,
    ReferenceClip,
    ReferenceLoadError,
    ReferenceNotFoundError,
)

logger = logging.getLogger(__name__)

# Resolved via `git ls-remote https://github.com/QwenLM/Qwen3-TTS.git HEAD` on 2026-12-25.
QWEN3_TTS_LICENSE = "Apache-2.0"
QWEN3_TTS_REPO_URL = "https://github.com/QwenLM/Qwen3-TTS.git"
QWEN3_TTS_COMMIT_SHA = "022e286b98fbec7e1e916cb940cdf532cd9f488e"
QWEN3_TTS_MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
QWEN3_TTS_SENTINEL_FILE = "model.safetensors"
QWEN3_TTS_SAMPLE_RATE = 24000

# Resolved via `git ls-remote https://github.com/facebookresearch/audioseal.git HEAD` on 2026-12-25.
AUDIOSEAL_COMMIT_SHA = "704b86e554506736f9b0a77fe7613f6dfd785e5b"
AUDIOSEAL_MODEL_NAME = "audioseal_wm_streaming"
AUDIOSEAL_SAMPLE_RATE = 16000
AUDIOSEAL_FRAME_SAMPLES_16K = 320
AUDIOSEAL_FRAME_SAMPLES_24K = 480  # 320 * (24000 / 16000) = exact 20 ms window

QWEN3_TTS_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": ["L4", "A10G"],
    "scaledown_window": 300,
    "timeout": 120,
}

WatermarkFrameFn = Callable[[list[float]], list[float]]
Qwen3SynthBackend = Callable[[Sequence[ReferenceClip], str, str, str], tuple[bytes, str, int]]


class Qwen3TTSNotReadyError(RuntimeError):
    """Raised when Qwen3-TTS weights are not loaded in this environment."""


def _downsample_24k_to_16k(samples_24k: list[float]) -> list[float]:
    """Linear 3:2 downsampler mapping 480 samples @ 24 kHz -> 320 samples @ 16 kHz."""
    if not samples_24k:
        return []
    out_len = max(1, (len(samples_24k) * 2 + 2) // 3)
    out: list[float] = []
    max_idx = len(samples_24k) - 1
    for i in range(out_len):
        pos = i * 1.5
        lo = int(pos)
        hi = min(max_idx, lo + 1)
        frac = pos - lo
        out.append(samples_24k[lo] * (1.0 - frac) + samples_24k[hi] * frac)
    return out


def _upsample_16k_to_24k(samples_16k: list[float], target_len: int) -> list[float]:
    """Linear 2:3 upsampler mapping 16 kHz residual back to exact 24 kHz length."""
    if target_len <= 0:
        return []
    if not samples_16k:
        return [0.0] * target_len
    max_idx = len(samples_16k) - 1
    out: list[float] = []
    for i in range(target_len):
        pos = i * (2.0 / 3.0)
        lo = int(pos)
        hi = min(max_idx, lo + 1)
        frac = pos - lo
        out.append(samples_16k[lo] * (1.0 - frac) + samples_16k[hi] * frac)
    return out


class ResidualAudioSealStream:
    """Buffers 24 kHz audio in 20 ms windows, computes AudioSeal residual at 16 kHz (320 samples),
    upsamples ONLY the residual to 24 kHz (preserving >8 kHz sibilance), and trims EOS padding.
    """

    def __init__(self, watermark_frame_16k_fn: WatermarkFrameFn) -> None:
        self._watermark_fn = watermark_frame_16k_fn
        self._pending_24k: list[float] = []

    def _apply_window(self, window_24k: list[float], *, original_len: int) -> list[float]:
        in_16k = _downsample_24k_to_16k(window_24k)
        if len(in_16k) < AUDIOSEAL_FRAME_SAMPLES_16K:
            in_16k = in_16k + [0.0] * (AUDIOSEAL_FRAME_SAMPLES_16K - len(in_16k))
        elif len(in_16k) > AUDIOSEAL_FRAME_SAMPLES_16K:
            in_16k = in_16k[:AUDIOSEAL_FRAME_SAMPLES_16K]

        wm_16k = self._watermark_fn(in_16k)
        residual_16k = [wm_16k[i] - in_16k[i] for i in range(AUDIOSEAL_FRAME_SAMPLES_16K)]
        residual_24k = _upsample_16k_to_24k(residual_16k, original_len)
        return [
            max(-1.0, min(1.0, window_24k[i] + residual_24k[i]))
            for i in range(original_len)
        ]

    def push_24k(self, chunk_24k: list[float]) -> list[float]:
        self._pending_24k.extend(chunk_24k)
        out: list[float] = []
        while len(self._pending_24k) >= AUDIOSEAL_FRAME_SAMPLES_24K:
            win = self._pending_24k[:AUDIOSEAL_FRAME_SAMPLES_24K]
            del self._pending_24k[:AUDIOSEAL_FRAME_SAMPLES_24K]
            out.extend(self._apply_window(win, original_len=AUDIOSEAL_FRAME_SAMPLES_24K))
        return out

    def flush_eos(self) -> list[float]:
        if not self._pending_24k:
            return []
        orig_len = len(self._pending_24k)
        padded = self._pending_24k + [0.0] * (AUDIOSEAL_FRAME_SAMPLES_24K - orig_len)
        self._pending_24k.clear()
        return self._apply_window(padded, original_len=orig_len)


def load_audioseal_watermarker() -> WatermarkFrameFn:
    """Load Meta AudioSeal 0.2 causal streaming generator (16 kHz) supporting full-clip or frame calls."""
    import torch  # type: ignore[import-not-found]
    from audioseal import AudioSeal  # type: ignore[import-not-found]

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    generator = AudioSeal.load_generator(AUDIOSEAL_MODEL_NAME).to(device)
    generator.eval()

    def _watermark_16k(frame_samples: list[float]) -> list[float]:
        with torch.no_grad():
            wav = torch.tensor(frame_samples, dtype=torch.float32, device=device).view(1, 1, -1)
            wm = generator.get_watermark(wav, sample_rate=AUDIOSEAL_SAMPLE_RATE)
            out = (wav + wm).squeeze(0).squeeze(0).cpu().tolist()
        return [float(x) for x in out]

    _watermark_16k.supports_batch = True  # type: ignore[attr-defined]
    return _watermark_16k


def apply_residual_audioseal_24k(
    samples_24k: list[float],
    watermark_fn: WatermarkFrameFn,
) -> list[float]:
    """Apply AudioSeal 16 kHz residual watermark onto 24 kHz audio (preserving >8 kHz sibilance)."""
    if not samples_24k:
        return []
    if getattr(watermark_fn, "supports_batch", False):
        in_16k = _downsample_24k_to_16k(samples_24k)
        wm_16k = watermark_fn(in_16k)
        residual_16k = [wm_16k[i] - in_16k[i] for i in range(len(in_16k))]
        residual_24k = _upsample_16k_to_24k(residual_16k, len(samples_24k))
        return [
            max(-1.0, min(1.0, samples_24k[i] + residual_24k[i]))
            for i in range(len(samples_24k))
        ]
    wm_stream = ResidualAudioSealStream(watermark_fn)
    return wm_stream.push_24k(samples_24k) + wm_stream.flush_eos()


def _load_qwen3tts_model(
    model_dir: str,
    *,
    volume: Any | None = None,
) -> Any:
    """Download/load Qwen3-TTS Base voice-clone weights onto the shared `/weights` Volume."""
    import torch  # type: ignore[import-not-found]
    from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
    from qwen_tts import Qwen3TTSModel  # type: ignore[import-not-found]

    if torch.cuda.is_available():
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True

    target_dir = Path(model_dir)
    sentinel_path = target_dir / QWEN3_TTS_SENTINEL_FILE
    if not (
        (sentinel_path.is_file() and sentinel_path.stat().st_size > 0)
        or any(target_dir.glob("*.safetensors"))
    ):
        repo_id = os.environ.get("QWEN3_TTS_MODEL_ID", QWEN3_TTS_MODEL_ID).strip() or QWEN3_TTS_MODEL_ID
        target_dir.mkdir(parents=True, exist_ok=True)
        snapshot_download(repo_id=repo_id, local_dir=str(target_dir))
        if not any(target_dir.glob("*.safetensors")):
            raise RuntimeError("Qwen3-TTS download incomplete: no .safetensors checkpoint found")
        if volume is not None and callable(getattr(volume, "commit", None)):
            volume.commit()

    return Qwen3TTSModel.from_pretrained(
        str(target_dir),
        device_map="cuda:0",
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
    )


def _samples_to_pcm16(samples: list[float]) -> bytes:
    import array

    clamped = [max(-1.0, min(1.0, float(s))) for s in samples]
    return array.array("h", (int(round(s * 32767.0)) for s in clamped)).tobytes()


_PROMPT_CACHE_MAX = 8
_prompt_cache_lock = __import__("threading").Lock()
_prompt_cache: "dict[str, Any]" = {}


def _get_or_create_voice_prompt(engine: Any, primary_ref: ReferenceClip) -> Any | None:
    """Cache precomputed Qwen3-TTS voice clone prompts keyed by ref audio + transcript hash."""
    if not callable(getattr(engine, "create_voice_clone_prompt", None)):
        return None
    import hashlib

    key = hashlib.sha256(
        primary_ref.wav_bytes + b"\x00" + (primary_ref.transcript or "").encode("utf-8")
    ).hexdigest()
    with _prompt_cache_lock:
        cached = _prompt_cache.get(key)
        if cached is not None:
            return cached
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(primary_ref.wav_bytes)
        ref_path = Path(tmp.name)
    try:
        prompt = engine.create_voice_clone_prompt(
            ref_audio=str(ref_path),
            ref_text=primary_ref.transcript or None,
            x_vector_only_mode=not bool(primary_ref.transcript),
        )
    finally:
        ref_path.unlink(missing_ok=True)
    with _prompt_cache_lock:
        if len(_prompt_cache) >= _PROMPT_CACHE_MAX:
            _prompt_cache.pop(next(iter(_prompt_cache)))
        _prompt_cache[key] = prompt
    return prompt


def _run_qwen3tts_backend(
    engine: Any,
    refs: Sequence[ReferenceClip],
    clean_text: str,
    language: str,
    *,
    watermark_fn: WatermarkFrameFn | None = None,
) -> tuple[bytes, str, int]:
    """Run Qwen3-TTS zero-shot cloning (cached prompt), optional residual AudioSeal, and encode Ogg/Opus."""
    primary_ref = refs[0]
    voice_prompt = _get_or_create_voice_prompt(engine, primary_ref)
    if voice_prompt is not None:
        wavs, sr = engine.generate_voice_clone(
            text=clean_text,
            language=language or "English",
            voice_clone_prompt=voice_prompt,
        )
    else:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(primary_ref.wav_bytes)
            ref_path = Path(tmp.name)
        try:
            wavs, sr = engine.generate_voice_clone(
                text=clean_text,
                language=language or "English",
                ref_audio=str(ref_path),
                ref_text=primary_ref.transcript or None,
            )
        finally:
            ref_path.unlink(missing_ok=True)

    if not wavs:
        raise RuntimeError("Qwen3-TTS produced empty audio")
    sample_rate = int(sr or QWEN3_TTS_SAMPLE_RATE)
    raw = wavs[0]
    samples = raw.detach().cpu().tolist() if hasattr(raw, "detach") else list(raw)
    if not samples:
        raise RuntimeError("Qwen3-TTS returned zero samples")

    if watermark_fn is not None and sample_rate == QWEN3_TTS_SAMPLE_RATE:
        samples = apply_residual_audioseal_24k(samples, watermark_fn)

    limited = soft_limit_pcm_float(samples)
    if not isinstance(limited, list):
        limited = list(limited)
    pcm_int16 = _samples_to_pcm16(limited)
    duration_ms = max(0, int(round(len(limited) / sample_rate * 1000.0)))
    opus_bytes = encode_pcm_to_ogg_opus(pcm_int16, sample_rate=sample_rate, channels=1)
    return opus_bytes, OPUS_MEDIA_TYPE, duration_ms


class Qwen3TTSService:
    """Zero-shot Apache-2.0 voice cloning service backed by Qwen3-TTS + residual AudioSeal."""

    def __init__(
        self,
        *,
        ref_cache: ReferenceCache | None = None,
        synth_backend: Qwen3SynthBackend | None = None,
        ready: bool = False,
        cold_ms: int = 0,
        audioseal_enabled: bool | None = None,
    ) -> None:
        self._ref_cache = ref_cache or ReferenceCache()
        self._synth_backend = synth_backend
        self.is_ready = bool(ready) and synth_backend is not None
        self.cold_ms = max(0, int(cold_ms))
        self.audioseal_enabled = (
            audioseal_enabled
            if audioseal_enabled is not None
            else os.environ.get("AUDIOSEAL_ENABLED", "1").strip() not in ("0", "false", "no")
        )

    def warm(self, handle: str | None = None, version: int | None = None) -> dict[str, Any]:
        if handle is not None and version is not None:
            self._ref_cache.get(handle, version)
        return {
            "ready": self.is_ready,
            "license": QWEN3_TTS_LICENSE,
            "audioseal": self.audioseal_enabled,
            "cold_ms": self.cold_ms,
        }

    def synthesize(
        self,
        handle: str,
        version: int,
        raw_text: str,
        *,
        mood: str = "neutral",
        language: str = "English",
    ) -> dict[str, Any]:
        clean_handle = validate_handle(handle)
        clean_version = validate_version(version)
        clean_text = validate_text(raw_text, max_len=MAX_TEXT_LEN)

        if not self.is_ready or self._synth_backend is None:
            raise Qwen3TTSNotReadyError("Qwen3-TTS model is not loaded")

        refs = self._ref_cache.get(clean_handle, clean_version)
        audio_bytes, media_type, duration_ms = self._synth_backend(
            refs,
            clean_text,
            (mood or "neutral").strip() or "neutral",
            (language or "English").strip() or "English",
        )
        if not audio_bytes:
            raise RuntimeError("Qwen3-TTS returned empty audio")
        return {
            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
            "media_type": media_type or OPUS_MEDIA_TYPE,
            "sample_rate": QWEN3_TTS_SAMPLE_RATE,
            "duration_ms": int(duration_ms),
            "audioseal": self.audioseal_enabled,
        }


def build_qwen3tts_image(modal_mod: Any):
    return (
        modal_mod.Image.debian_slim(python_version="3.11")
        .apt_install("git", "ffmpeg", "libsndfile1")
        .run_commands(
            f"git clone {QWEN3_TTS_REPO_URL} /opt/qwen3-tts",
            f"git -C /opt/qwen3-tts checkout {QWEN3_TTS_COMMIT_SHA}",
            "pip install --no-cache-dir /opt/qwen3-tts",
        )
        .pip_install(
            "torch>=2.7,<2.9",
            "torchaudio>=2.7,<2.9",
            "audioseal>=0.2.0",
            "boto3>=1.35.0",
            "fastapi>=0.115.0",
            "httpx>=0.27.0",
            "huggingface_hub>=0.25.0",
            "pydantic>=2.7.0",
            "soundfile>=0.12.1",
            "numpy>=1.26.0",
        )
        .run_commands(
            "python -c \"import torch; from audioseal import AudioSeal; assert hasattr(torch.jit, 'script'); print('QWEN3_AUDIOSEAL_OK', torch.__version__)\"",
        )
        .add_local_python_source("gpu")
    )


def create_qwen3tts_app(service: Qwen3TTSService | None = None):
    from fastapi import Depends, FastAPI, HTTPException
    from pydantic import BaseModel, Field, field_validator

    svc = service or Qwen3TTSService()
    require_secret = make_internal_secret_dependency()
    app = FastAPI(title="ParaMe Qwen3-TTS (Apache-2.0)")

    class SynthRequest(BaseModel):
        handle: str
        version: int
        text: str = Field(..., min_length=1, max_length=MAX_TEXT_LEN)
        mood: str = "neutral"
        language: str = "English"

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

    @app.get("/health", dependencies=[Depends(require_secret)])
    def health() -> dict[str, Any]:
        return {
            "status": "ready" if svc.is_ready else "not_loaded",
            "ok": svc.is_ready,
            "ready": svc.is_ready,
            "license": QWEN3_TTS_LICENSE,
            "audioseal": svc.audioseal_enabled,
            "cold_ms": svc.cold_ms,
        }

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
            return svc.synthesize(
                req.handle,
                req.version,
                req.text,
                mood=req.mood,
                language=req.language,
            )
        except Qwen3TTSNotReadyError as exc:
            raise HTTPException(status_code=503, detail="Qwen3-TTS model is not loaded") from exc
        except ReferenceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Reference audio not found") from exc
        except ReferenceLoadError as exc:
            raise HTTPException(status_code=502, detail="Failed to load reference audio") from exc
        except Exception as exc:
            logger.warning("Qwen3-TTS synth error: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Qwen3-TTS synthesis failed") from exc

    return app


def _warmup_qwen3tts_runtime(engine: Any, watermark_fn: WatermarkFrameFn | None) -> None:
    """Best-effort one-time CUDA/cuDNN + AudioSeal warmup so turn 1 avoids JIT stalls."""
    try:
        import math
        import struct
        import wave

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = Path(tmp.name)
        try:
            sr = QWEN3_TTS_SAMPLE_RATE
            frames = struct.pack(
                f"<{sr}h",
                *(int(4000 * math.sin(2.0 * math.pi * 220.0 * i / sr)) for i in range(sr)),
            )
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(frames)
            engine.generate_voice_clone(
                text="Hi.",
                language="English",
                ref_audio=str(wav_path),
                ref_text="Hi.",
                max_new_tokens=8,
            )
        finally:
            wav_path.unlink(missing_ok=True)
        if watermark_fn is not None:
            apply_residual_audioseal_24k([0.0] * 2400, watermark_fn)
    except Exception as exc:
        logger.warning("Qwen3-TTS warmup skipped: %s", type(exc).__name__)


def start_qwen3tts_service(volume: Any | None = None) -> Qwen3TTSService:
    """Initialize Qwen3-TTS L4 runtime + optional AudioSeal watermarker inside Modal container."""
    t0 = time.monotonic()
    model_dir = os.environ.get("QWEN3_TTS_MODEL_DIR", f"{WEIGHTS_MOUNT_PATH}/qwen3-tts-1.7b-base")
    audioseal_enabled = os.environ.get("AUDIOSEAL_ENABLED", "1").strip() not in ("0", "false", "no")
    engine = _load_qwen3tts_model(model_dir, volume=volume)
    watermark_fn = load_audioseal_watermarker() if audioseal_enabled else None
    _warmup_qwen3tts_runtime(engine, watermark_fn)
    cold_ms = int(round((time.monotonic() - t0) * 1000.0))
    return Qwen3TTSService(
        ref_cache=ReferenceCache(),
        synth_backend=lambda refs, text, _mood, language: _run_qwen3tts_backend(
            engine,
            refs,
            text,
            language,
            watermark_fn=watermark_fn,
        ),
        ready=True,
        cold_ms=cold_ms,
        audioseal_enabled=audioseal_enabled,
    )
