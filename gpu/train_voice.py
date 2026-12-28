"""Modal GPU voice training pipeline (`train_voice`: consent + refs + Piper + RVC v2).

Orchestrates pinned upstream open-source CLIs directly with zero custom PyTorch training
loops:
- `speechbrain/speechbrain` (Apache-2.0): ECAPA-TDNN consent verification gate
- `OHF-Voice/piper1-gpl` (GPL-3.0-or-later): invoked via subprocess in `/opt/piper-venv`
  for process-level GPL isolation
- `IAHispano/Applio` (MIT): headless CLI (`preprocess -> extract -> train -> index`)

All heavy/cloud dependencies (`modal`, `speechbrain`, `huggingface_hub`) are imported
lazily so pure-Python orchestration tests run without Modal, PyTorch, or GPU access.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import random
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from gpu.common import (
    WEIGHTS_MOUNT_PATH,
    R2Client,
    piper_model_keys,
    post_webhook,
    s1mini_ref_keys,
    validate_handle,
    validate_r2_key,
    validate_version,
)

logger = logging.getLogger(__name__)

# Resolved directly via `git ls-remote <repo> HEAD` on 2026-12-19.
PIPER_REPO_URL = "https://github.com/OHF-Voice/piper1-gpl.git"
PIPER_COMMIT_SHA = "cb32f9bd2cbb308aa01bb2c5503190654d22641d"
PIPER_LICENSE = "GPL-3.0-or-later"

APPLIO_REPO_URL = "https://github.com/IAHispano/Applio.git"
APPLIO_COMMIT_SHA = "f6d1a022940899db60174b05acac7970300cfdee"
APPLIO_LICENSE = "MIT"

SPEECHBRAIN_REPO_URL = "https://github.com/speechbrain/speechbrain.git"
SPEECHBRAIN_COMMIT_SHA = "c672b6607d195b1fd2bf6e66c4b1eb281798bc02"
SPEECHBRAIN_LICENSE = "Apache-2.0"

ECAPA_MODEL_ID = "speechbrain/spkrec-ecapa-voxceleb"
ECAPA_SAMPLE_RATE = 16000
PIPER_PYTHON_BIN = "/opt/piper-venv/bin/python"
APPLIO_CORE_PATH = "/opt/applio/core.py"

TRAIN_VOICE_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": ["L4", "A10G"],
    "timeout": 5400,
}

# Conservative Modal L4 estimate (~$0.80/hr); verify against live Modal pricing before billing.
MODAL_L4_CENTS_PER_HOUR = 80.0
MODAL_L4_CENTS_PER_SECOND = MODAL_L4_CENTS_PER_HOUR / 3600.0

CONSENT_COSINE_THRESHOLD = 0.65
CONSENT_SAMPLE_COUNT = 5
TOP_SPEECH_REFS = 3
SING_REF_MAX_SECONDS = 20.0
MIN_SINGING_SECONDS_FOR_RVC = 180.0
PIPER_SAMPLE_RATE = 22050
TARGET_LUFS = -19.0
STUDIO_AUDIO_FILTER = (
    f"highpass=f=80,afftdn=nr=10:nf=-50:tn=1,"
    f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,"
    "alimiter=limit=0.89:attack=5:release=50"
)
T1_REF_SAMPLE_RATE = 24000
MAX_PIPER_EPOCHS = 120
RVC_EPOCHS = 200
SUBPROCESS_TIMEOUT_SECONDS = 3600
GROQ_WHISPER_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"
MAX_SEGMENT_SECONDS = 12.0
MIN_SEGMENT_SECONDS = 1.5

PIPELINE_STAGES: tuple[str, ...] = (
    "consent_check",
    "picking_refs",
    "training_piper",
    "training_rvc",
    "uploading",
    "done",
)

STAGE_PROGRESS: dict[str, float] = {
    "consent_check": 0.10,
    "picking_refs": 0.25,
    "training_piper": 0.45,
    "training_rvc": 0.70,
    "uploading": 0.90,
    "done": 1.00,
}

RunnerFn = Callable[[Sequence[str], Path | None], Any]
EmbedderFn = Callable[[Path], Sequence[float]]
WebhookFn = Callable[[str, dict[str, Any]], Any]
ConsentVerifyFn = Callable[[str, dict[str, Any], str | None], Any]
BaseCheckpointDownloaderFn = Callable[[Path], bool]
TranscriberFn = Callable[[Path], dict[str, Any] | None]


class ConsentMismatchError(RuntimeError):
    """Raised when consent.wav ECAPA-TDNN cosine similarity falls below threshold."""


def estimate_modal_l4_cost_cents(elapsed_s: float) -> float:
    """Estimate Modal L4 GPU cost in cents from wall-clock elapsed seconds."""
    if not math.isfinite(elapsed_s) or elapsed_s < 0.0:
        return 0.0
    return round(elapsed_s * MODAL_L4_CENTS_PER_SECOND, 4)


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Pure-Python cosine similarity guarding dimension mismatch, NaN/Inf, and zero norms."""
    if len(vec_a) == 0 or len(vec_a) != len(vec_b):
        raise ValueError("Embedding vectors must be non-empty and have matching dimensions")
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a_raw, b_raw in zip(vec_a, vec_b):
        a = float(a_raw)
        b = float(b_raw)
        if not (math.isfinite(a) and math.isfinite(b)):
            raise ValueError("Embedding vectors must contain only finite numbers")
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def _validate_take_key(handle: str, take: dict[str, Any]) -> str:
    key = validate_r2_key(str(take.get("r2_key", "")))
    expected_prefix = f"voice/{handle}/takes/"
    if not key.startswith(expected_prefix):
        raise ValueError(f"Take key must reside under {expected_prefix}")
    return key


def _take_snr_db(take: dict[str, Any]) -> float:
    rms = take.get("rms_db")
    floor = take.get("noise_floor_db")
    if rms is None or floor is None:
        return 0.0
    snr = float(rms) - float(floor)
    return snr if math.isfinite(snr) else 0.0


def _dedupe_takes(takes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the latest entry per prompt_id (or r2_key if prompt_id is absent)."""
    deduped: dict[str, dict[str, Any]] = {}
    for take in takes:
        prompt_id = str(take.get("prompt_id") or "").strip()
        r2_key = str(take.get("r2_key") or "").strip()
        identity = f"p:{prompt_id}" if prompt_id else f"k:{r2_key}"
        deduped[identity] = take
    return list(deduped.values())


def rank_speech_takes(
    takes: Sequence[dict[str, Any]],
    *,
    limit: int = TOP_SPEECH_REFS,
) -> list[dict[str, Any]]:
    """Rank unique speech takes by SNR, neutral pitch variance, and 10-15 s duration fit."""

    def _score(take: dict[str, Any]) -> tuple[float, float, float]:
        snr = _take_snr_db(take)
        raw_pv = take.get("pitch_variance")
        pitch_penalty = float(raw_pv) if isinstance(raw_pv, (int, float)) and math.isfinite(float(raw_pv)) else 0.5
        dur = float(take.get("duration_s") or 0.0)
        if 10.0 <= dur <= 15.0:
            dur_score = 1.0
        else:
            dist = min(abs(dur - 10.0), abs(dur - 15.0))
            dur_score = max(0.0, 1.0 - (dist / 30.0))
        composite = snr - (pitch_penalty * 10.0) + (dur_score * 5.0)
        return (composite, snr, -pitch_penalty)

    selected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_prompts: set[str] = set()
    for take in sorted(takes, key=_score, reverse=True):
        r2_key = str(take.get("r2_key") or "").strip()
        prompt_id = str(take.get("prompt_id") or "").strip()
        if (r2_key and r2_key in seen_keys) or (prompt_id and prompt_id in seen_prompts):
            continue
        selected.append(take)
        if r2_key:
            seen_keys.add(r2_key)
        if prompt_id:
            seen_prompts.add(prompt_id)
        if len(selected) >= limit:
            break
    return selected


def rank_singing_takes(takes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank singing takes by SNR and proximity to a clean 20-second reference clip."""

    def _score(take: dict[str, Any]) -> tuple[float, float]:
        snr = _take_snr_db(take)
        dur = float(take.get("duration_s") or 0.0)
        dur_penalty = abs(dur - 20.0) * 0.25
        return (snr - dur_penalty, snr)

    return sorted(takes, key=_score, reverse=True)


def adaptive_piper_epochs(speech_duration_s: float) -> int:
    """Choose Piper fine-tune epoch count inversely with dataset duration (<= 120)."""
    if speech_duration_s <= 600.0:
        return MAX_PIPER_EPOCHS
    if speech_duration_s <= 1200.0:
        return 90
    return 60


def _default_runner(cmd: Sequence[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )
    if proc.returncode != 0:
        tail_err = (proc.stderr or "").strip()[-800:]
        tail_out = (proc.stdout or "").strip()[-400:]
        detail = tail_err or tail_out
        logger.error("Subprocess failed rc=%s cmd=%s stderr=%s", proc.returncode, cmd[0], detail)
        raise RuntimeError(
            f"Training command failed: {cmd[0]} (exit {proc.returncode}): {detail}"
            if detail
            else f"Training command failed: {cmd[0]} (exit {proc.returncode})"
        )
    return proc


def _load_audio_tensor(audio_path: Path) -> tuple[Any, int]:
    """Load WAV audio as a float32 `(channels, samples)` tensor without requiring torchcodec."""
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        import torchaudio  # type: ignore[import-not-found]

        signal, sample_rate = torchaudio.load(str(audio_path))
        return signal, int(sample_rate)

    try:
        import soundfile as sf  # type: ignore[import-not-found]

        data, sample_rate = sf.read(str(audio_path), dtype="float32", always_2d=True)
        return torch.from_numpy(data.T.copy()), int(sample_rate)
    except ImportError:
        pass

    import wave
    import numpy as np  # type: ignore[import-not-found]

    try:
        with wave.open(str(audio_path), "rb") as wf:
            sample_rate = wf.getframerate()
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())
        if sampwidth == 2:
            arr = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
        elif sampwidth == 4:
            arr = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
        elif sampwidth == 1:
            arr = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        else:
            raise ValueError(f"Unsupported WAV sample width: {sampwidth}")
        return torch.from_numpy(arr.reshape(-1, channels).T.copy()), int(sample_rate)
    except (wave.Error, ValueError, OSError):
        import torchaudio  # type: ignore[import-not-found]

        signal, sample_rate = torchaudio.load(str(audio_path))
        return signal, int(sample_rate)


def _prepare_ecapa_signal(signal: Any, sample_rate: int, torchaudio_mod: Any) -> Any:
    """Downmix multi-channel audio to mono (1, N) and resample to 16 kHz for ECAPA-TDNN."""
    if signal.ndim == 1:
        signal = signal.unsqueeze(0)
    elif signal.ndim == 2 and signal.shape[0] > 1:
        signal = signal.mean(dim=0, keepdim=True)
    elif signal.ndim != 2:
        raise ValueError(f"Unsupported audio tensor shape for ECAPA-TDNN: {tuple(signal.shape)}")

    if int(sample_rate) != ECAPA_SAMPLE_RATE:
        signal = torchaudio_mod.functional.resample(signal, int(sample_rate), ECAPA_SAMPLE_RATE)
    return signal


def _make_default_embedder(weights_dir: Path, volume: Any | None = None) -> EmbedderFn:
    cached: dict[str, Any] = {}

    def _embed(audio_path: Path) -> list[float]:
        classifier = cached.get("classifier")
        if classifier is None:
            from speechbrain.inference.speaker import EncoderClassifier  # type: ignore[import-not-found]

            savedir = weights_dir / "speechbrain" / "spkrec-ecapa-voxceleb"
            sentinel = savedir / "embedding_model.ckpt"
            had_sentinel = sentinel.exists()
            savedir.mkdir(parents=True, exist_ok=True)
            classifier = EncoderClassifier.from_hparams(
                source=ECAPA_MODEL_ID,
                savedir=str(savedir),
            )
            if not had_sentinel and sentinel.exists() and volume is not None:
                volume.commit()
            cached["classifier"] = classifier

        import torchaudio  # type: ignore[import-not-found]

        signal, sample_rate = _load_audio_tensor(audio_path)
        mono_16k = _prepare_ecapa_signal(signal, sample_rate, torchaudio)
        emb = classifier.encode_batch(mono_16k)
        raw_list = emb.squeeze().tolist()
        if not isinstance(raw_list, list) or any(isinstance(x, list) for x in raw_list):
            raise RuntimeError("ECAPA-TDNN returned unexpected non-1D embedding shape")
        return [float(x) for x in raw_list]

    return _embed


DEFAULT_PIPER_BASE_REPO = "rhasspy/piper-checkpoints"
DEFAULT_PIPER_BASE_FILE = "en/en_US/lessac/medium/epoch=2164-step=1355540.ckpt"
DEFAULT_PIPER_BASE_REPO_TYPE = "dataset"


def _default_base_checkpoint_downloader(dest_ckpt: Path) -> bool:
    """Download a base English Piper checkpoint when absent from the weights volume."""
    repo_id = os.environ.get("PIPER_BASE_CHECKPOINT_REPO", "").strip() or DEFAULT_PIPER_BASE_REPO
    filename = os.environ.get("PIPER_BASE_CHECKPOINT_FILE", "").strip() or DEFAULT_PIPER_BASE_FILE
    repo_type = (
        os.environ.get("PIPER_BASE_CHECKPOINT_REPO_TYPE", "").strip()
        or (DEFAULT_PIPER_BASE_REPO_TYPE if repo_id == DEFAULT_PIPER_BASE_REPO else "model")
    )

    from huggingface_hub import hf_hub_download  # type: ignore[import-not-found]

    dest_ckpt.parent.mkdir(parents=True, exist_ok=True)
    downloaded = Path(hf_hub_download(repo_id=repo_id, filename=filename, repo_type=repo_type))
    shutil.copy2(downloaded, dest_ckpt)
    return dest_ckpt.exists()


def post_consent_verification(
    url: str,
    payload: dict[str, Any],
    auth_token: str | None = None,
    *,
    internal_secret: str | None = None,
    client: Any | None = None,
    timeout_s: float = 15.0,
) -> Any:
    """POST verified ECAPA-TDNN consent score to ``/api/consent/verify``.

    Matches ``backend/routers/consent.py:VerifyRequest`` and sends
    ``X-Internal-Secret`` (plus ``Authorization: Bearer <token>`` required by
    ``require_clerk_user``).
    """
    secret = (
        internal_secret
        if internal_secret is not None
        else os.environ.get("INTERNAL_API_SECRET", "")
    ).strip()
    if not secret:
        raise ValueError("INTERNAL_API_SECRET is not configured")
    token = (auth_token or "").strip()
    if not token:
        raise ValueError("consent_auth_token is required by POST /api/consent/verify")

    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-Internal-Secret": secret,
        "Authorization": f"Bearer {token}",
    }
    if client is not None:
        resp = client.post(url, content=body, headers=headers, timeout=timeout_s)
        resp.raise_for_status()
        return resp

    import httpx

    with httpx.Client(timeout=timeout_s) as http_client:
        resp = http_client.post(url, content=body, headers=headers, timeout=timeout_s)
        resp.raise_for_status()
        return resp


def _commit_volume_if_present(volume: Any | None) -> None:
    if volume is not None and callable(getattr(volume, "commit", None)):
        volume.commit()


def _emit_webhook(
    webhook_fn: WebhookFn | None,
    webhook_base_url: str | None,
    path: str,
    body: dict[str, Any],
) -> None:
    if webhook_fn is None or not webhook_base_url:
        return
    url = f"{webhook_base_url.rstrip('/')}{path}"
    webhook_fn(url, body)


def _clean_wav_studio(src: Path, dst: Path, sample_rate: int, runner: RunnerFn) -> None:
    """Highpass, gently denoise, loudness-normalize (-19 LUFS), and peak-limit without clipping quiet speech."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    runner(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-af",
            STUDIO_AUDIO_FILTER,
            str(dst),
        ],
        None,
    )


def _preprocess_wav_for_piper(src: Path, dst: Path, runner: RunnerFn) -> None:
    """Resample to 22.05 kHz mono with studio denoise, normalization, and peak limiting."""
    _clean_wav_studio(src, dst, PIPER_SAMPLE_RATE, runner)


def _slice_wav_segment(
    src: Path,
    dst: Path,
    start_s: float,
    end_s: float,
    sample_rate: int,
    runner: RunnerFn,
) -> None:
    """Extract and studio-clean a timestamped speech segment into a mono WAV."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    dur_s = max(0.2, float(end_s) - float(start_s))
    runner(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-ss",
            f"{max(0.0, float(start_s)):.3f}",
            "-t",
            f"{dur_s:.3f}",
            "-i",
            str(src),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-af",
            STUDIO_AUDIO_FILTER,
            str(dst),
        ],
        None,
    )


def _split_long_segment(
    start_s: float,
    end_s: float,
    text: str,
    *,
    words: Sequence[dict[str, Any]] | None = None,
    min_s: float = MIN_SEGMENT_SECONDS,
    max_s: float = MAX_SEGMENT_SECONDS,
) -> list[tuple[float, float, str]]:
    """Split an overlong Whisper segment (> max_s) cleanly on word/punctuation boundaries."""
    dur = end_s - start_s
    if dur <= max_s:
        return [(start_s, end_s, text)] if dur >= min_s else []

    if words:
        span_words = []
        for w in words:
            try:
                ws = float(w["start"])
                we = float(w["end"])
            except (KeyError, TypeError, ValueError):
                continue
            wtxt = str(w.get("word") or "").strip()
            if not wtxt or we <= start_s - 0.1 or ws >= end_s + 0.1:
                continue
            span_words.append((max(start_s, ws), min(end_s, we), wtxt))
        if span_words:
            parts: list[tuple[float, float, str]] = []
            buf: list[tuple[float, float, str]] = []
            for idx, item in enumerate(span_words):
                buf.append(item)
                buf_dur = buf[-1][1] - buf[0][0]
                is_punct = item[2].endswith((".", "?", "!", ",", ";"))
                next_gap = (span_words[idx + 1][0] - item[1]) if idx + 1 < len(span_words) else 9.0
                if buf_dur >= max_s or (buf_dur >= 6.0 and (is_punct or next_gap >= 0.25)):
                    seg_txt = " ".join(x[2] for x in buf).replace("|", " ").strip()
                    if seg_txt and (buf[-1][1] - buf[0][0]) >= min_s:
                        parts.append((buf[0][0], buf[-1][1], seg_txt))
                    buf = []
            if buf:
                seg_txt = " ".join(x[2] for x in buf).replace("|", " ").strip()
                buf_dur = buf[-1][1] - buf[0][0]
                if seg_txt and buf_dur >= min_s:
                    parts.append((buf[0][0], buf[-1][1], seg_txt))
                elif seg_txt and parts and (buf[-1][1] - parts[-1][0]) <= max_s + 3.0:
                    parts[-1] = (parts[-1][0], buf[-1][1], f"{parts[-1][2]} {seg_txt}".strip())
            if parts:
                return parts

    # Fallback: split proportionally by whitespace/punctuation when word timestamps are absent.
    tokens = text.split()
    if len(tokens) < 2:
        return []
    n_chunks = max(2, int(math.ceil(dur / max_s)))
    target_chars = max(1.0, len(text) / n_chunks)
    total_chars = max(1, len(text))
    chunks: list[tuple[float, float, str]] = []
    cur_tokens: list[str] = []
    chars_before = 0
    cur_chars = 0
    for tok in tokens:
        cur_tokens.append(tok)
        cur_chars += len(tok) + 1
        at_punct = tok.endswith((".", "?", "!", ",", ";"))
        remaining_tokens = len(tokens) - (sum(len(c[2].split()) for c in chunks) + len(cur_tokens))
        if remaining_tokens > 0 and (cur_chars >= target_chars or (at_punct and cur_chars >= target_chars * 0.7)):
            seg_txt = " ".join(cur_tokens).strip()
            s = start_s + dur * (chars_before / total_chars)
            e = start_s + dur * ((chars_before + cur_chars) / total_chars)
            if seg_txt and (e - s) >= min_s:
                chunks.append((s, e, seg_txt))
            chars_before += cur_chars
            cur_tokens = []
            cur_chars = 0
    if cur_tokens:
        seg_txt = " ".join(cur_tokens).strip()
        s = start_s + dur * (chars_before / total_chars)
        e = end_s
        if seg_txt and (e - s) >= min_s:
            chunks.append((s, e, seg_txt))
    return chunks


def _merge_whisper_segments(
    raw_segments: Sequence[dict[str, Any]],
    *,
    words: Sequence[dict[str, Any]] | None = None,
    min_s: float = MIN_SEGMENT_SECONDS,
    max_s: float = MAX_SEGMENT_SECONDS,
) -> list[tuple[float, float, str]]:
    """Split overlong Whisper segments and merge short adjacent ones into 1.5–12 s utterances."""
    cleaned: list[tuple[float, float, str]] = []
    for seg in raw_segments:
        txt = str(seg.get("text") or "").replace("|", " ").replace("\n", " ").strip()
        if not txt:
            continue
        try:
            start_s = max(0.0, float(seg["start"]))
            end_s = float(seg["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end_s <= start_s:
            continue
        if (end_s - start_s) > max_s:
            cleaned.extend(
                _split_long_segment(
                    start_s,
                    end_s,
                    txt,
                    words=words,
                    min_s=min_s,
                    max_s=max_s,
                )
            )
        else:
            cleaned.append((start_s, end_s, txt))

    if not cleaned:
        return []

    merged: list[tuple[float, float, str]] = []
    cur_start, cur_end, cur_text = cleaned[0]
    for start_s, end_s, txt in cleaned[1:]:
        gap_s = max(0.0, start_s - cur_end)
        combined_dur = end_s - cur_start
        if (cur_end - cur_start) < 4.5 and gap_s <= 1.2 and combined_dur <= max_s:
            cur_end = end_s
            cur_text = f"{cur_text} {txt}".strip()
        else:
            if min_s <= (cur_end - cur_start) <= max_s + 2.0:
                merged.append((cur_start, cur_end, cur_text))
            cur_start, cur_end, cur_text = start_s, end_s, txt
    if min_s <= (cur_end - cur_start) <= max_s + 2.0:
        merged.append((cur_start, cur_end, cur_text))
    return merged


def _default_groq_transcriber(audio_path: Path) -> dict[str, Any] | None:
    """Best-effort Groq Whisper verbose_json transcription with 429 retry backoff."""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        import httpx  # type: ignore[import-not-found]
    except ImportError:
        return None

    wav_bytes = audio_path.read_bytes()
    for attempt in range(3):
        try:
            resp = httpx.post(
                GROQ_WHISPER_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                files=[
                    ("file", (audio_path.name, wav_bytes, "audio/wav")),
                    ("model", (None, GROQ_WHISPER_MODEL)),
                    ("response_format", (None, "verbose_json")),
                    ("timestamp_granularities[]", (None, "segment")),
                    ("timestamp_granularities[]", (None, "word")),
                ],
                timeout=90.0,
            )
            if resp.status_code == 429 and attempt < 2:
                time.sleep(8.0 * (attempt + 1))
                continue
            if resp.status_code != 200:
                logger.warning("Groq Whisper transcription returned %s for %s", resp.status_code, audio_path.name)
                return None
            return resp.json()
        except Exception as exc:
            logger.warning("Groq Whisper transcription error for %s: %s", audio_path.name, type(exc).__name__)
            if attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
    return None


def _trim_sing_ref_wav(src: Path, dst: Path, duration_s: float, runner: RunnerFn) -> Path:
    """Trim singing reference to 20 s via ffmpeg when longer than SING_REF_MAX_SECONDS."""
    if duration_s <= SING_REF_MAX_SECONDS:
        return src
    dst.parent.mkdir(parents=True, exist_ok=True)
    runner(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src),
            "-t",
            str(int(SING_REF_MAX_SECONDS)),
            "-ac",
            "1",
            str(dst),
        ],
        None,
    )
    return dst


def _write_piper_metadata(takes: Sequence[dict[str, Any]], wav_paths: Sequence[Path], meta_path: Path) -> None:
    lines: list[str] = []
    for take, wav_path in zip(takes, wav_paths):
        transcript = str(take.get("transcript") or "").replace("|", " ").replace("\n", " ").strip()
        if not transcript:
            raise ValueError(f"Missing transcript for speech take {take.get('prompt_id', wav_path.stem)}")
        lines.append(f"{wav_path.name}|{transcript}")
    meta_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _find_latest_checkpoint(ckpt_dir: Path) -> Path:
    last_ckpt = ckpt_dir / "last.ckpt"
    if last_ckpt.exists():
        return last_ckpt
    matches = sorted(ckpt_dir.rglob("*.ckpt"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not matches:
        raise RuntimeError("Piper training finished without producing a checkpoint")
    return matches[0]


def run_train_voice_pipeline(
    job_id: str,
    payload: dict[str, Any],
    *,
    r2: R2Client | None = None,
    embedder: EmbedderFn | None = None,
    runner: RunnerFn | None = None,
    webhook_fn: WebhookFn | None = None,
    consent_verify_fn: ConsentVerifyFn | None = None,
    base_checkpoint_downloader: BaseCheckpointDownloaderFn | None = None,
    transcriber: TranscriberFn | None = None,
    volume: Any | None = None,
    workdir: Path | None = None,
    weights_dir: Path | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Execute the full consent -> refs -> Piper -> RVC v2 -> upload training pipeline."""
    t_start = time.monotonic()

    handle = validate_handle(payload["handle"])
    version = validate_version(int(payload.get("version", 1)))
    consent_take = payload.get("consent_take")
    speech_takes = _dedupe_takes(list(payload.get("speech_takes") or []))
    singing_takes = _dedupe_takes(list(payload.get("singing_takes") or []))
    webhook_base_url = (
        str(payload.get("webhook_base_url") or "").strip()
        or os.environ.get("BACKEND_PUBLIC_URL", "").strip()
        or os.environ.get("API_BASE_URL", "").strip()
        or None
    )

    if not isinstance(consent_take, dict):
        raise ValueError("consent_take is required")
    if not speech_takes:
        raise ValueError("At least 1 speech take is required")

    # Fail fast before downloading or burning GPU if any speech take lacks a transcript.
    for take in speech_takes:
        if not str(take.get("transcript") or "").strip():
            raise ValueError(
                f"Speech take {take.get('prompt_id', '<unknown>')} is missing a non-empty transcript"
            )

    # Validate all R2 keys upfront to block cross-persona reads or path traversal.
    consent_key = _validate_take_key(handle, consent_take)
    speech_keys = [_validate_take_key(handle, take) for take in speech_takes]
    singing_keys = [_validate_take_key(handle, take) for take in singing_takes]

    storage = r2 if r2 is not None else R2Client()
    exec_runner = runner if runner is not None else _default_runner
    hook = webhook_fn if webhook_fn is not None else post_webhook
    resolved_weights_dir = Path(weights_dir) if weights_dir is not None else Path(WEIGHTS_MOUNT_PATH)
    speaker_embedder = embedder if embedder is not None else _make_default_embedder(resolved_weights_dir, volume)
    downloader = (
        base_checkpoint_downloader
        if base_checkpoint_downloader is not None
        else _default_base_checkpoint_downloader
    )
    asr_transcriber: TranscriberFn | None = (
        transcriber
        if transcriber is not None
        else (_default_groq_transcriber if runner is None else None)
    )
    sampler = rng if rng is not None else random.Random()

    def _report_stage(stage: str, partial: dict[str, Any] | None = None) -> None:
        body: dict[str, Any] = {"stage": stage, "progress": STAGE_PROGRESS[stage]}
        if partial is not None:
            body["partial"] = partial
        _emit_webhook(hook, webhook_base_url, f"/internal/jobs/{job_id}/progress", body)

    def _report_failure(error_code: str) -> None:
        elapsed_s = time.monotonic() - t_start
        _emit_webhook(
            hook,
            webhook_base_url,
            f"/internal/jobs/{job_id}/complete",
            {
                "status": "failed",
                "error": error_code,
                "provider": "modal",
                "units": round(elapsed_s, 3),
                "est_cost_cents": estimate_modal_l4_cost_cents(elapsed_s),
            },
        )

    owns_tmp = workdir is None
    root_dir = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="parame-train-"))
    root_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Consent verification gate (ECAPA-TDNN cosine >= 0.65 vs 5 random speech takes)
        _report_stage("consent_check")
        consent_path = root_dir / "consent.wav"
        if not storage.download_file(storage.private_bucket, consent_key, consent_path):
            raise FileNotFoundError(f"Missing consent take in R2: {consent_key}")

        sample_indices = sampler.sample(
            range(len(speech_takes)),
            min(CONSENT_SAMPLE_COUNT, len(speech_takes)),
        )
        speech_dir = root_dir / "speech_raw"
        downloaded_speech: dict[int, Path] = {}
        for idx in range(len(speech_takes)):
            local_path = speech_dir / f"speech_{idx:04d}.wav"
            if not storage.download_file(storage.private_bucket, speech_keys[idx], local_path):
                raise FileNotFoundError(f"Missing speech take in R2: {speech_keys[idx]}")
            downloaded_speech[idx] = local_path

        consent_audio_sha256 = hashlib.sha256(consent_path.read_bytes()).hexdigest()
        consent_emb = speaker_embedder(consent_path)
        sims = [
            cosine_similarity(consent_emb, speaker_embedder(downloaded_speech[idx]))
            for idx in sample_indices
        ]
        mean_cosine = sum(sims) / len(sims)
        if mean_cosine < CONSENT_COSINE_THRESHOLD:
            _report_failure("consent_mismatch")
            raise ConsentMismatchError(
                f"consent_mismatch: mean cosine {mean_cosine:.3f} < {CONSENT_COSINE_THRESHOLD}"
            )

        consent_emb_key = validate_r2_key(f"voice/{handle}/consent/v{version}/embedding.json")
        storage.put_bytes(
            storage.private_bucket,
            consent_emb_key,
            json.dumps(
                {
                    "model": ECAPA_MODEL_ID,
                    "embedding": list(consent_emb),
                    "mean_cosine": mean_cosine,
                    "audio_sha256": consent_audio_sha256,
                }
            ).encode("utf-8"),
            content_type="application/json",
        )

        # Best-effort EU AI Act Art. 50 consent_ledger submission when the caller supplied
        # both a challenge nonce and owner bearer token (personas.consent_verified_at is also
        # persisted atomically by the HMAC-signed /internal/jobs/{id}/complete webhook).
        consent_ledger_recorded = False
        consent_nonce = str(payload.get("consent_nonce") or "").strip().upper()
        consent_auth_token = str(payload.get("consent_auth_token") or "").strip() or None
        if consent_nonce and webhook_base_url:
            verify_body = {
                "persona_handle": handle,
                "nonce": consent_nonce,
                "audio_sha256": consent_audio_sha256,
                "cosine_score": round(mean_cosine, 6),
            }
            verify_url = f"{webhook_base_url.rstrip('/')}/api/consent/verify"
            if consent_verify_fn is not None:
                try:
                    consent_verify_fn(verify_url, verify_body, consent_auth_token)
                    consent_ledger_recorded = True
                except Exception as exc:
                    logger.warning(
                        "Best-effort /api/consent/verify failed for handle=%s: %s",
                        handle,
                        type(exc).__name__,
                    )
            elif consent_auth_token and os.environ.get("INTERNAL_API_SECRET", "").strip():
                try:
                    post_consent_verification(verify_url, verify_body, consent_auth_token)
                    consent_ledger_recorded = True
                except Exception as exc:
                    logger.warning(
                        "Best-effort /api/consent/verify failed for handle=%s: %s",
                        handle,
                        type(exc).__name__,
                    )
            else:
                logger.info(
                    "Skipping /api/consent/verify for handle=%s: consent_auth_token or INTERNAL_API_SECRET missing",
                    handle,
                )

        # 2. Reference selection (top 3 speech refs -> studio-cleaned 24 kHz t1_ref, cleanest singing ref -> seed_vc_ref)
        _report_stage("picking_refs", {"consent_cosine": round(mean_cosine, 4)})
        top_speech = rank_speech_takes(speech_takes, limit=TOP_SPEECH_REFS)
        ref_pairs = s1mini_ref_keys(handle, count=len(top_speech))
        t1_ref_keys: list[str] = []
        speech_index_by_key = {key: idx for idx, key in enumerate(speech_keys)}
        clean_ref_dir = root_dir / "refs_clean"
        asr_cache: dict[int, dict[str, Any] | None] = {}
        precomputed_asr = payload.get("asr_by_key") if isinstance(payload.get("asr_by_key"), dict) else {}

        def _get_asr(src_idx: int) -> dict[str, Any] | None:
            if src_idx in asr_cache:
                return asr_cache[src_idx]
            take_key = str(speech_takes[src_idx].get("r2_key") or "")
            if take_key and isinstance(precomputed_asr.get(take_key), dict):
                asr_cache[src_idx] = precomputed_asr[take_key]
                return asr_cache[src_idx]
            if asr_transcriber is None:
                return None
            asr_cache[src_idx] = asr_transcriber(downloaded_speech[src_idx])
            return asr_cache[src_idx]

        for ref_i, (take, (wav_key, txt_key)) in enumerate(zip(top_speech, ref_pairs)):
            src_idx = speech_index_by_key[take["r2_key"]]
            cleaned_ref_path = clean_ref_dir / f"ref_{ref_i + 1}.wav"
            _clean_wav_studio(downloaded_speech[src_idx], cleaned_ref_path, T1_REF_SAMPLE_RATE, exec_runner)
            wav_bytes = cleaned_ref_path.read_bytes()
            ref_transcript = str(take.get("transcript") or "").strip()
            prompt_id = str(take.get("prompt_id") or "")
            # Only transcribe free-form interview takes or missing transcripts; exact-script
            # takes keep canonical text so ASR typos never corrupt rare words or homophones.
            if not ref_transcript or prompt_id.startswith("interview_"):
                asr_res = _get_asr(src_idx)
                asr_text = str((asr_res or {}).get("text") or "").strip()
                if asr_text:
                    ref_transcript = asr_text
            txt_bytes = ref_transcript.encode("utf-8")
            storage.put_bytes(storage.private_bucket, wav_key, wav_bytes, content_type="audio/wav")
            storage.put_bytes(storage.private_bucket, txt_key, txt_bytes, content_type="text/plain; charset=utf-8")
            t1_ref_keys.append(wav_key)

        singing_dir = root_dir / "singing_raw"
        downloaded_singing: dict[str, Path] = {}
        for idx, s_key in enumerate(singing_keys):
            local_sing = singing_dir / f"sing_{idx:04d}.wav"
            if not storage.download_file(storage.private_bucket, s_key, local_sing):
                raise FileNotFoundError(f"Missing singing take in R2: {s_key}")
            downloaded_singing[s_key] = local_sing

        seed_vc_ref_key: str | None = None
        if singing_takes:
            best_sing = rank_singing_takes(singing_takes)[0]
            best_sing_src = downloaded_singing[best_sing["r2_key"]]
            best_sing_dur = float(best_sing.get("duration_s") or 0.0)
            sing_ref_path = _trim_sing_ref_wav(
                best_sing_src,
                root_dir / "sing_ref_trimmed.wav",
                best_sing_dur,
                exec_runner,
            )
            seed_vc_ref_key = validate_r2_key(f"voice/{handle}/refs/sing_ref.wav")
            storage.put_bytes(
                storage.private_bucket,
                seed_vc_ref_key,
                sing_ref_path.read_bytes(),
                content_type="audio/wav",
            )

        # 3. Piper fine-tune (OHF-Voice/piper1-gpl isolated subprocess CLI)
        speech_duration_s = sum(float(t.get("duration_s") or 0.0) for t in speech_takes)
        piper_epochs = adaptive_piper_epochs(speech_duration_s)
        _report_stage("training_piper", {"piper_epochs": piper_epochs})

        # Build studio-cleaned, verbatim-aligned Piper training dataset.
        # For free-form interview_* takes, transcribe + segment via Whisper when available
        # so ~80% of recorded creator speech is preserved instead of discarded.
        piper_wav_dir = root_dir / "piper_dataset" / "wavs"
        piper_wavs: list[Path] = []
        piper_takes: list[dict[str, Any]] = []
        utt_idx = 0

        for src_idx, take in enumerate(speech_takes):
            prompt_id = str(take.get("prompt_id") or "")
            is_interview = prompt_id.startswith("interview_")
            asr_res = _get_asr(src_idx) if is_interview else None

            if is_interview:
                segs = _merge_whisper_segments(
                    list((asr_res or {}).get("segments") or []),
                    words=list((asr_res or {}).get("words") or []) or None,
                )
                if segs:
                    for start_s, end_s, seg_text in segs:
                        out_wav = piper_wav_dir / f"utt_{utt_idx:04d}.wav"
                        _slice_wav_segment(
                            downloaded_speech[src_idx],
                            out_wav,
                            start_s,
                            end_s,
                            PIPER_SAMPLE_RATE,
                            exec_runner,
                        )
                        piper_wavs.append(out_wav)
                        piper_takes.append({**take, "transcript": seg_text})
                        utt_idx += 1
                    continue
                # Fallback: keep interview takes only if we lack >= 3 exact-script takes.
                exact_count = sum(
                    1 for t in speech_takes if not str(t.get("prompt_id") or "").startswith("interview_")
                )
                if exact_count >= 3:
                    continue

            transcript = str(take.get("transcript") or "").strip()
            if not transcript and asr_transcriber is not None:
                fallback_asr = _get_asr(src_idx)
                transcript = str((fallback_asr or {}).get("text") or "").strip()
            out_wav = piper_wav_dir / f"utt_{utt_idx:04d}.wav"
            _preprocess_wav_for_piper(downloaded_speech[src_idx], out_wav, exec_runner)
            piper_wavs.append(out_wav)
            piper_takes.append({**take, "transcript": transcript})
            utt_idx += 1

        if not piper_takes:
            raise RuntimeError("No valid speech utterances prepared for Piper training")

        metadata_csv = root_dir / "piper_dataset" / "metadata.csv"
        _write_piper_metadata(piper_takes, piper_wavs, metadata_csv)

        base_ckpt = resolved_weights_dir / "piper" / "base_en" / "model.ckpt"
        if not base_ckpt.exists():
            downloaded_ok = downloader(base_ckpt)
            if downloaded_ok and base_ckpt.exists():
                _commit_volume_if_present(volume)
            elif not base_ckpt.exists():
                raise RuntimeError("Base Piper English checkpoint is unavailable")

        piper_ckpt_dir = root_dir / "piper_runs"
        piper_cache_dir = root_dir / "piper_cache"
        piper_export_dir = root_dir / "piper_export"
        piper_ckpt_dir.mkdir(parents=True, exist_ok=True)
        piper_cache_dir.mkdir(parents=True, exist_ok=True)
        piper_export_dir.mkdir(parents=True, exist_ok=True)
        piper_onnx_path = piper_export_dir / "model.onnx"
        piper_json_path = piper_export_dir / "model.onnx.json"
        piper_batch_size = max(1, min(8, len(piper_takes)))
        piper_num_test = max(1, min(3, len(piper_takes) // 10)) if len(piper_takes) >= 2 else 0

        exec_runner(
            [
                PIPER_PYTHON_BIN,
                "-m",
                "piper_tts.train",
                "fit",
                "--data.voice_name",
                handle,
                "--data.csv_path",
                str(metadata_csv),
                "--data.audio_dir",
                str(piper_wav_dir),
                "--model.sample_rate",
                str(PIPER_SAMPLE_RATE),
                "--data.espeak_voice",
                "en-us",
                "--data.cache_dir",
                str(piper_cache_dir),
                "--data.config_path",
                str(piper_json_path),
                "--data.batch_size",
                str(piper_batch_size),
                "--data.num_test_examples",
                str(piper_num_test),
                "--data.num_workers",
                "0",
                "--model.warmstart_ckpt",
                str(base_ckpt),
                "--trainer.max_epochs",
                str(piper_epochs),
                "--trainer.default_root_dir",
                str(piper_ckpt_dir),
            ],
            None,
        )
        trained_ckpt = _find_latest_checkpoint(piper_ckpt_dir)
        exec_runner(
            [
                PIPER_PYTHON_BIN,
                "-m",
                "piper_tts.train.export_onnx",
                "--checkpoint",
                str(trained_ckpt),
                "--output-file",
                str(piper_onnx_path),
            ],
            None,
        )
        if not piper_onnx_path.exists() or not piper_json_path.exists():
            raise RuntimeError("Piper ONNX export did not produce model.onnx and model.onnx.json")

        # 4. RVC v2 training via IAHispano/Applio headless CLI (if >= 3 min singing takes)
        singing_duration_s = sum(float(t.get("duration_s") or 0.0) for t in singing_takes)
        rvc_trained = False
        rvc_pth_path: Path | None = None
        rvc_index_path: Path | None = None
        if singing_duration_s >= MIN_SINGING_SECONDS_FOR_RVC:
            _report_stage("training_rvc", {"rvc_skipped": False, "epochs": RVC_EPOCHS})
            rvc_out_dir = root_dir / "rvc_out"
            model_name = f"{handle}_v{version}"
            exec_runner(
                [
                    "python",
                    APPLIO_CORE_PATH,
                    "preprocess",
                    "--model_name",
                    model_name,
                    "--dataset_path",
                    str(singing_dir),
                    "--sample_rate",
                    "40000",
                ],
                None,
            )
            exec_runner(
                [
                    "python",
                    APPLIO_CORE_PATH,
                    "extract",
                    "--model_name",
                    model_name,
                    "--f0_method",
                    "rmvpe",
                    "--sample_rate",
                    "40000",
                ],
                None,
            )
            exec_runner(
                [
                    "python",
                    APPLIO_CORE_PATH,
                    "train",
                    "--model_name",
                    model_name,
                    "--total_epoch",
                    str(RVC_EPOCHS),
                    "--sample_rate",
                    "40000",
                    "--output_dir",
                    str(rvc_out_dir),
                ],
                None,
            )
            exec_runner(
                [
                    "python",
                    APPLIO_CORE_PATH,
                    "index",
                    "--model_name",
                    model_name,
                    "--output_dir",
                    str(rvc_out_dir),
                ],
                None,
            )
            rvc_pth_path = rvc_out_dir / "model.pth"
            rvc_index_path = rvc_out_dir / "added.index"
            if not rvc_pth_path.exists() or not rvc_index_path.exists():
                raise RuntimeError("Applio RVC training did not produce model.pth and added.index")
            rvc_trained = True
        else:
            _report_stage(
                "training_rvc",
                {"rvc_skipped": True, "reason": "insufficient_singing_duration"},
            )

        # 5. Upload trained artifacts to R2
        _report_stage("uploading")
        piper_onnx_key, piper_json_key = piper_model_keys(handle, version)
        storage.put_bytes(
            storage.private_bucket,
            piper_onnx_key,
            piper_onnx_path.read_bytes(),
            content_type="application/octet-stream",
        )
        storage.put_bytes(
            storage.private_bucket,
            piper_json_key,
            piper_json_path.read_bytes(),
            content_type="application/json",
        )

        rvc_model_key: str | None = None
        rvc_index_key: str | None = None
        if rvc_trained and rvc_pth_path is not None and rvc_index_path is not None:
            rvc_model_key = validate_r2_key(f"voice/{handle}/rvc/v{version}/model.pth")
            rvc_index_key = validate_r2_key(f"voice/{handle}/rvc/v{version}/added.index")
            storage.put_bytes(
                storage.private_bucket,
                rvc_model_key,
                rvc_pth_path.read_bytes(),
                content_type="application/octet-stream",
            )
            storage.put_bytes(
                storage.private_bucket,
                rvc_index_key,
                rvc_index_path.read_bytes(),
                content_type="application/octet-stream",
            )

        elapsed_s = time.monotonic() - t_start
        est_cost_cents = estimate_modal_l4_cost_cents(elapsed_s)

        voice_models: list[dict[str, Any]] = [
            {
                "tier": "t1_ref",
                "provider": "modal_s1mini",
                "version": version,
                "r2_key": t1_ref_keys[0],
                "status": "ready",
            },
            {
                "tier": "t2_piper",
                "provider": "modal_piper",
                "version": version,
                "r2_key": piper_onnx_key,
                "status": "ready",
            },
        ]
        if seed_vc_ref_key is not None:
            voice_models.append(
                {
                    "tier": "seed_vc_ref",
                    "provider": "modal_seed_vc",
                    "version": version,
                    "r2_key": seed_vc_ref_key,
                    "status": "ready",
                }
            )
        if rvc_model_key is not None:
            voice_models.append(
                {
                    "tier": "rvc",
                    "provider": "modal_rvc",
                    "version": version,
                    "r2_key": rvc_model_key,
                    "status": "ready",
                }
            )

        result: dict[str, Any] = {
            "handle": handle,
            "version": version,
            "consent_cosine": round(mean_cosine, 4),
            "consent_audio_sha256": consent_audio_sha256,
            "consent_verified": True,
            "consent_ledger_recorded": consent_ledger_recorded,
            "consent_embedding_key": consent_emb_key,
            "t1_ref_keys": t1_ref_keys,
            "seed_vc_ref_key": seed_vc_ref_key,
            "piper_model_key": piper_onnx_key,
            "piper_config_key": piper_json_key,
            "piper_epochs": piper_epochs,
            "rvc_trained": rvc_trained,
            "rvc_model_key": rvc_model_key,
            "rvc_index_key": rvc_index_key,
            "voice_models": voice_models,
            "elapsed_s": round(elapsed_s, 3),
            "est_cost_cents": est_cost_cents,
        }

        # 6. Final stage + completion HMAC webhook
        _report_stage("done", {"version": version, "rvc_trained": rvc_trained})
        _emit_webhook(
            hook,
            webhook_base_url,
            f"/internal/jobs/{job_id}/complete",
            {
                "status": "completed",
                "provider": "modal",
                "units": round(elapsed_s, 3),
                "est_cost_cents": est_cost_cents,
                "result": result,
            },
        )
        return result
    except ConsentMismatchError:
        raise
    except Exception:
        _report_failure("train_voice_failed")
        raise
    finally:
        if owns_tmp:
            shutil.rmtree(root_dir, ignore_errors=True)


def build_train_voice_image(modal_mod: Any):
    """Build Modal L4 image with isolated Piper GPL venv, Applio CLI, and SpeechBrain."""
    return (
        modal_mod.Image.debian_slim(python_version="3.11")
        .apt_install("git", "ffmpeg", "espeak-ng", "python3-venv", "libsndfile1")
        .run_commands(
            # Isolated GPL-3.0-or-later Piper training worker venv
            f"git clone {PIPER_REPO_URL} /opt/piper1-gpl",
            f"git -C /opt/piper1-gpl checkout {PIPER_COMMIT_SHA}",
            "python3 -m venv /opt/piper-venv",
            "/opt/piper-venv/bin/pip install --no-cache-dir /opt/piper1-gpl[train]",
            # Pinned MIT Applio headless RVC v2 trainer
            f"git clone {APPLIO_REPO_URL} /opt/applio",
            f"git -C /opt/applio checkout {APPLIO_COMMIT_SHA}",
            "pip install --no-cache-dir -r /opt/applio/requirements.txt",
            # Pinned Apache-2.0 SpeechBrain for ECAPA-TDNN consent verification
            f"git clone {SPEECHBRAIN_REPO_URL} /opt/speechbrain",
            f"git -C /opt/speechbrain checkout {SPEECHBRAIN_COMMIT_SHA}",
            "pip install --no-cache-dir /opt/speechbrain boto3 httpx huggingface_hub torchaudio",
        )
        .run_commands(
            # Pin torch/torchaudio < 2.9 in isolated Piper venv (PyTorch 2.13 removed torch.jit.script).
            "/opt/piper-venv/bin/pip install --no-cache-dir --force-reinstall --index-url https://download.pytorch.org/whl/cu128 'torch>=2.7,<2.9' 'torchaudio>=2.7,<2.9'",
            "/opt/piper-venv/bin/python -c \"import torch, torchaudio, piper_tts.train.__main__, piper_tts.train.export_onnx; assert hasattr(torch.jit, 'script'); print('PIPER_VENV_OK', torch.__version__, torchaudio.__version__)\"",
        )
        .run_commands(
            # Compile Piper's Cython monotonic_align extension into the installed venv package.
            (
                "cd /opt/piper1-gpl/src/piper_tts/train/vits/monotonic_align && "
                "rm -rf build core.c monotonic_align piper_tts && "
                "mkdir -p piper_tts/train/vits/monotonic_align && "
                "/opt/piper-venv/bin/python setup.py build_ext --inplace && "
                "DST=$(/opt/piper-venv/bin/python -c \"import os, piper_tts; print(os.path.join(os.path.dirname(piper_tts.__file__), 'train/vits/monotonic_align'))\") && "
                "mkdir -p \"$DST/monotonic_align\" && "
                "cp piper_tts/train/vits/monotonic_align/core*.so \"$DST/monotonic_align/\" && "
                "/opt/piper-venv/bin/python -c \"from piper_tts.train.vits.monotonic_align import maximum_path; print('MONOTONIC_ALIGN_OK', maximum_path)\""
            ),
        )
        .add_local_python_source("gpu")
    )


def register_train_voice_fn(app: Any, modal_mod: Any, weights_volume: Any, secret: Any):
    """Register the `train_voice` L4 Modal function on the given Modal App."""
    image = build_train_voice_image(modal_mod)

    @app.function(
        image=image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[secret],
        **TRAIN_VOICE_RESOURCE_CONFIG,
    )
    def train_voice(job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return run_train_voice_pipeline(
            job_id=job_id,
            payload=payload,
            volume=weights_volume,
        )

    return train_voice
