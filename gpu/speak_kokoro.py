"""Apache-2.0 Kokoro-82M Modal CPU synthesis service with optional AudioSeal marking."""

import base64
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from gpu.common import (
    MAX_TEXT_LEN,
    OPUS_MEDIA_TYPE,
    encode_pcm_to_ogg_opus,
    make_internal_secret_dependency,
    soft_limit_pcm_float,
    validate_text,
)
from gpu.speak_qwen3tts import ResidualAudioSealStream, load_audioseal_watermarker

logger = logging.getLogger(__name__)

# Resolved via `git ls-remote https://github.com/hexgrad/kokoro.git HEAD` on 2026-12-25.
KOKORO_REPO_URL = "https://github.com/hexgrad/kokoro.git"
KOKORO_COMMIT_SHA = "dfb907a02bba8152ca444717ca5d78747ccb4bec"
KOKORO_LICENSE = "Apache-2.0"
KOKORO_MODEL_ID = "hexgrad/Kokoro-82M"
KOKORO_SAMPLE_RATE = 24000

_VOICE_RE = re.compile(r"^[a-z]{2}_[a-z0-9_]{1,40}$")
_SUPPORTED_LANG_CODES = frozenset({"a", "b", "e", "f", "h", "i", "j", "p", "z"})

KOKORO_RESOURCE_CONFIG: dict[str, Any] = {
    "cpu": 2.0,
    "memory": 1536,
    "scaledown_window": 300,
    "timeout": 60,
}


class KokoroNotReadyError(RuntimeError):
    """Raised when the Kokoro-82M runtime is not loaded in this environment."""


def validate_kokoro_voice(voice: str) -> str:
    """Validate a Kokoro voice identifier such as ``af_heart`` or ``bm_george``."""
    if not isinstance(voice, str):
        raise ValueError("voice must be a string")
    clean = voice.strip().lower()
    if not _VOICE_RE.fullmatch(clean):
        raise ValueError("voice must match '<lang><gender>_<name>' (e.g. 'af_heart')")
    return clean


def _lang_code_for_voice(voice: str) -> str:
    first = voice[:1].lower()
    return first if first in _SUPPORTED_LANG_CODES else "a"


def _float_samples_to_pcm16(samples: list[float]) -> bytes:
    import array

    clamped = [max(-1.0, min(1.0, float(s))) for s in samples]
    pcm = array.array("h", (int(round(s * 32767.0)) for s in clamped))
    return pcm.tobytes()


def _load_kokoro_runtime(
    *,
    audioseal_enabled: bool = True,
    weights_dir: Path | None = None,
) -> Callable[[str, str], bytes]:
    """Build a lazy per-language Kokoro KPipeline synth closure with optional AudioSeal."""
    from kokoro import KPipeline  # type: ignore[import-not-found]

    pipelines: dict[str, Any] = {}
    lock = threading.Lock()
    if weights_dir is not None:
        os.environ.setdefault("HF_HOME", str(Path(weights_dir) / "hf"))

    watermark_fn = load_audioseal_watermarker() if audioseal_enabled else None

    def _get_pipeline(lang_code: str) -> Any:
        with lock:
            pipe = pipelines.get(lang_code)
            if pipe is None:
                pipe = KPipeline(lang_code=lang_code)
                pipelines[lang_code] = pipe
            return pipe

    def _synth(clean_text: str, voice: str) -> bytes:
        pipe = _get_pipeline(_lang_code_for_voice(voice))
        wm_stream = ResidualAudioSealStream(watermark_fn) if watermark_fn is not None else None
        out_samples: list[float] = []
        for _graphemes, _phonemes, audio in pipe(clean_text, voice=voice, speed=1.0):
            if audio is None:
                continue
            chunk = audio.detach().cpu().tolist() if hasattr(audio, "detach") else list(audio)
            if wm_stream is not None:
                chunk = wm_stream.push_24k(chunk)
            out_samples.extend(chunk)
        if wm_stream is not None:
            out_samples.extend(wm_stream.flush_eos())
        if not out_samples:
            raise RuntimeError("Kokoro produced empty audio")
        limited = soft_limit_pcm_float(out_samples)
        if not isinstance(limited, list):
            limited = list(limited)
        return _float_samples_to_pcm16(limited)

    return _synth


class KokoroService:
    """Thin CPU wrapper around Kokoro-82M keeping GPL Piper cleanly isolated."""

    def __init__(
        self,
        *,
        synth_fn: Callable[[str, str], bytes] | None = None,
        audioseal_enabled: bool | None = None,
        cold_ms: int = 0,
    ) -> None:
        self._synth_fn = synth_fn
        self.audioseal_enabled = (
            audioseal_enabled
            if audioseal_enabled is not None
            else os.environ.get("AUDIOSEAL_ENABLED", "1").strip() not in ("0", "false", "no")
        )
        self.cold_ms = max(0, int(cold_ms))

    @property
    def is_ready(self) -> bool:
        return self._synth_fn is not None

    def warm(self) -> dict[str, Any]:
        return {
            "ready": self.is_ready,
            "license": KOKORO_LICENSE,
            "audioseal": self.audioseal_enabled,
            "cold_ms": self.cold_ms,
        }

    def synthesize(self, text: str, voice: str = "af_heart") -> bytes:
        clean = validate_text(text, max_len=MAX_TEXT_LEN)
        clean_voice = validate_kokoro_voice(voice)
        if self._synth_fn is None:
            raise KokoroNotReadyError("Kokoro model runtime not loaded in this environment")
        audio = self._synth_fn(clean, clean_voice)
        if not audio:
            raise RuntimeError("Kokoro produced empty audio")
        return audio

    def synthesize_opus_json(self, text: str, voice: str = "af_heart") -> dict[str, Any]:
        pcm_int16 = self.synthesize(text, voice=voice)
        opus_bytes = encode_pcm_to_ogg_opus(pcm_int16, sample_rate=KOKORO_SAMPLE_RATE, channels=1)
        duration_ms = max(0, int(round((len(pcm_int16) // 2) / KOKORO_SAMPLE_RATE * 1000.0)))
        return {
            "audio_b64": base64.b64encode(opus_bytes).decode("ascii"),
            "media_type": OPUS_MEDIA_TYPE,
            "sample_rate": KOKORO_SAMPLE_RATE,
            "duration_ms": duration_ms,
            "audioseal": self.audioseal_enabled,
        }


def build_kokoro_image(modal_mod: Any):
    return (
        modal_mod.Image.debian_slim(python_version="3.11")
        .apt_install("espeak-ng", "ffmpeg", "libsndfile1")
        .pip_install(
            "kokoro>=0.9.4",
            "audioseal>=0.2.0",
            "fastapi>=0.115.0",
            "httpx>=0.27.0",
            "pydantic>=2.7.0",
            "soundfile>=0.12.1",
        )
        .run_commands(
            # Pin torch/torchaudio < 2.9 because AudioSeal imports @torch.jit.script (removed in torch 2.13+).
            "pip install --no-cache-dir --force-reinstall 'torch>=2.7,<2.9' 'torchaudio>=2.7,<2.9'",
            "python -c \"import torch; from audioseal import AudioSeal; assert hasattr(torch.jit, 'script'); print('KOKORO_AUDIOSEAL_OK', torch.__version__)\"",
        )
        .add_local_python_source("gpu")
    )


def create_kokoro_app(service: KokoroService | None = None):
    from fastapi import Depends, FastAPI, HTTPException, Response
    from pydantic import BaseModel, Field, field_validator

    svc = service or KokoroService()
    require_secret = make_internal_secret_dependency()
    app = FastAPI(title="ParaMe Kokoro-82M CPU (Apache-2.0)")

    class SynthRequest(BaseModel):
        text: str = Field(..., min_length=1, max_length=MAX_TEXT_LEN)
        voice: str = "af_heart"
        format: Literal["pcm", "opus_json"] = "pcm"

        @field_validator("text", mode="before")
        @classmethod
        def _check_text(cls, value: Any) -> str:
            return validate_text(value, max_len=MAX_TEXT_LEN)

        @field_validator("voice", mode="before")
        @classmethod
        def _check_voice(cls, value: Any) -> str:
            return validate_kokoro_voice(value)

    @app.get("/health", dependencies=[Depends(require_secret)])
    def health() -> dict[str, Any]:
        return {
            "status": "ready" if svc.is_ready else "not_loaded",
            "ok": svc.is_ready,
            "ready": svc.is_ready,
            "license": KOKORO_LICENSE,
            "audioseal": svc.audioseal_enabled,
            "cold_ms": svc.cold_ms,
        }

    @app.post("/warm", dependencies=[Depends(require_secret)])
    def warm() -> dict[str, Any]:
        return svc.warm()

    @app.post("/synth", dependencies=[Depends(require_secret)])
    def synth(req: SynthRequest):
        try:
            if req.format == "opus_json":
                return svc.synthesize_opus_json(req.text, voice=req.voice)
            audio = svc.synthesize(req.text, voice=req.voice)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KokoroNotReadyError as exc:
            raise HTTPException(status_code=503, detail="Kokoro model is not loaded") from exc
        except Exception as exc:
            logger.warning("Kokoro synth error: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Kokoro synthesis failed") from exc
        return Response(content=audio, media_type="audio/pcm")

    return app


def start_kokoro_service(weights_dir: Path | None = None) -> KokoroService:
    """Initialize Kokoro-82M runtime inside Modal CPU container."""
    t0 = time.monotonic()
    audioseal_enabled = os.environ.get("AUDIOSEAL_ENABLED", "1").strip() not in ("0", "false", "no")
    synth_fn = _load_kokoro_runtime(
        audioseal_enabled=audioseal_enabled,
        weights_dir=weights_dir,
    )
    cold_ms = int(round((time.monotonic() - t0) * 1000.0))
    return KokoroService(
        synth_fn=synth_fn,
        audioseal_enabled=audioseal_enabled,
        cold_ms=cold_ms,
    )
