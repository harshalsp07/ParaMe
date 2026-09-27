"""Modal GPU singing pipeline (`sing`).

Chains six pinned open-source tools via CLI / isolated subprocesses:
1. `composing`: `ACE-Music/ACE-Step-1.5` (MIT) -> 48 kHz stereo `raw_song.wav`
2. `separating`: `facebookresearch/demucs` (MIT, `htdemucs --two-stems=vocals`)
3. `converting`: `IAHispano/Applio` (MIT, headless `infer` CLI with `rmvpe` and octave
   auto pitch-shift) when `rvc_key` exists; otherwise isolated `Plachtaa/seed-vc`
   (GPL-3.0, archived late 2025) subprocess in `/opt/seed-vc-venv`
4. `mixing`: `ffmpeg` time-alignment, light vocal compression, and `-14 LUFS` `loudnorm`
   -> `mix.opus` (128 kbps stereo) and `vocals.opus` (64 kbps mono)
5. `animating`: `aigc3d/LAM_Audio2Expression` (Apache-2.0) -> compact ARKit-52
   `expressions.json` (30 fps quantized to 3 decimals, matching `twin-core::ExpressionTimeline`)
6. `aligning`: `SYSTRAN/faster-whisper` (`small`, MIT, word timestamps) merged back onto
   original lyrics lines -> `lyric_timings`

All heavy/cloud dependencies (`modal`, `faster_whisper`, `librosa`, `numpy`) are imported
lazily so pure-Python orchestration and contract tests run cleanly without Modal or GPU.
`Plachtaa/seed-vc` (GPL-3.0) is never imported in-process anywhere in this repository.
"""

from __future__ import annotations

import difflib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from gpu.common import (
    OPUS_MEDIA_TYPE,
    WEIGHTS_MOUNT_PATH,
    R2Client,
    post_webhook,
    validate_handle,
    validate_r2_key,
)

logger = logging.getLogger(__name__)

# Resolved directly via `git ls-remote <repo> HEAD` on 2026-12-20 (licenses verified at pinned SHA).
ACE_STEP_REPO_URL = "https://github.com/ACE-Music/ACE-Step-1.5.git"
ACE_STEP_COMMIT_SHA = "2e59c9d00d62c86ddb3d3b779203a20663f001f7"
ACE_STEP_LICENSE = "MIT"
ACE_STEP_ROOT_DIR = "/opt/ace-step"

DEMUCS_REPO_URL = "https://github.com/facebookresearch/demucs.git"
DEMUCS_COMMIT_SHA = "e976d93ecc3865e5757426930257e200846a520a"
DEMUCS_LICENSE = "MIT"
DEMUCS_BIN = "demucs"
DEMUCS_MODEL = "htdemucs"

# Reused pinned SHA from gpu/train_voice.py and gpu/THIRD_PARTY.md.
APPLIO_REPO_URL = "https://github.com/IAHispano/Applio.git"
APPLIO_COMMIT_SHA = "f6d1a022940899db60174b05acac7970300cfdee"
APPLIO_LICENSE = "MIT"
APPLIO_ROOT_DIR = "/opt/applio"
APPLIO_CORE_PATH = f"{APPLIO_ROOT_DIR}/core.py"

# Archived GPL-3.0 repo kept strictly inside its own isolated virtualenv subprocess.
SEED_VC_REPO_URL = "https://github.com/Plachtaa/seed-vc.git"
SEED_VC_COMMIT_SHA = "51383efd921027683c89e5348211d93ff12ac2a8"
SEED_VC_LICENSE = "GPL-3.0"
SEED_VC_ROOT_DIR = "/opt/seed-vc"
SEED_VC_PYTHON_BIN = "/opt/seed-vc-venv/bin/python"
SEED_VC_INFERENCE_SCRIPT = "/opt/seed-vc/inference.py"

LAM_A2E_REPO_URL = "https://github.com/aigc3d/LAM_Audio2Expression.git"
LAM_A2E_COMMIT_SHA = "02a703c3ea7d8e360eb43098eca85ee98a083529"
LAM_A2E_LICENSE = "Apache-2.0"
LAM_A2E_ROOT_DIR = "/opt/lam-audio2exp"
LAM_A2E_CONFIG_PATH = "configs/lam_audio2exp_config_streaming.py"
LAM_A2E_DEFAULT_WEIGHT = "pretrained_models/lam_audio2exp_streaming.tar"

FASTER_WHISPER_REPO_URL = "https://github.com/SYSTRAN/faster-whisper.git"
FASTER_WHISPER_COMMIT_SHA = "a2c9cae2717c23cc62daf01c0975b9b8e4ce4445"
FASTER_WHISPER_LICENSE = "MIT"
WHISPER_MODEL_SIZE = "small"

# Canonical Apple ARKit 52 blendshape names in alphabetical order.
# Must match `twin-core/src/timeline.rs::ARKIT_NAMES` exactly.
ARKIT_52_NAMES: tuple[str, ...] = (
    "browDownLeft",
    "browDownRight",
    "browInnerUp",
    "browOuterUpLeft",
    "browOuterUpRight",
    "cheekPuff",
    "cheekSquintLeft",
    "cheekSquintRight",
    "eyeBlinkLeft",
    "eyeBlinkRight",
    "eyeLookDownLeft",
    "eyeLookDownRight",
    "eyeLookInLeft",
    "eyeLookInRight",
    "eyeLookOutLeft",
    "eyeLookOutRight",
    "eyeLookUpLeft",
    "eyeLookUpRight",
    "eyeSquintLeft",
    "eyeSquintRight",
    "eyeWideLeft",
    "eyeWideRight",
    "jawForward",
    "jawLeft",
    "jawOpen",
    "jawRight",
    "mouthClose",
    "mouthDimpleLeft",
    "mouthDimpleRight",
    "mouthFrownLeft",
    "mouthFrownRight",
    "mouthFunnel",
    "mouthLeft",
    "mouthLowerDownLeft",
    "mouthLowerDownRight",
    "mouthPressLeft",
    "mouthPressRight",
    "mouthPucker",
    "mouthRight",
    "mouthRollLower",
    "mouthRollUpper",
    "mouthShrugLower",
    "mouthShrugUpper",
    "mouthSmileLeft",
    "mouthSmileRight",
    "mouthStretchLeft",
    "mouthStretchRight",
    "mouthUpperUpLeft",
    "mouthUpperUpRight",
    "noseSneerLeft",
    "noseSneerRight",
    "tongueOut",
)
_ARKIT_INDEX: dict[str, int] = {name: idx for idx, name in enumerate(ARKIT_52_NAMES)}

SING_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": ["A10G", "L4"],
    "timeout": 600,
}

# Conservative Modal L4 estimate (~$0.80/hr); verify against live Modal pricing before billing.
MODAL_L4_CENTS_PER_HOUR = 80.0
MODAL_L4_CENTS_PER_SECOND = MODAL_L4_CENTS_PER_HOUR / 3600.0

MIN_DURATION_S = 20
MAX_DURATION_S = 90
AUDIO_SAMPLE_RATE = 48000
MIX_OPUS_BITRATE = "128k"
VOCALS_OPUS_BITRATE = "64k"
EXPRESSIONS_FPS = 30
EXPRESSIONS_QUANTIZE_DECIMALS = 3
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
SUBPROCESS_TIMEOUT_SECONDS = 480

_SONG_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SECTION_HEADER_RE = re.compile(r"^\[[^\]]+\]$")
_WORD_TOKEN_RE = re.compile(r"[a-z0-9']+")

PIPELINE_STAGES: tuple[str, ...] = (
    "composing",
    "separating",
    "converting",
    "mixing",
    "animating",
    "aligning",
    "uploading",
    "done",
)

STAGE_PROGRESS: dict[str, float] = {
    "composing": 0.15,
    "separating": 0.30,
    "converting": 0.50,
    "mixing": 0.68,
    "animating": 0.80,
    "aligning": 0.90,
    "uploading": 0.96,
    "done": 1.00,
}

RunnerFn = Callable[[Sequence[str], Path | None], Any]
WebhookFn = Callable[[str, dict[str, Any]], Any]
ComposerFn = Callable[[str, str, int, Path], None]
ExpressionRunnerFn = Callable[[Path, Path, Path], None]
WordTranscriberFn = Callable[[Path], Sequence[dict[str, Any]]]
F0EstimatorFn = Callable[[Path], float | None]


def estimate_modal_l4_cost_cents(elapsed_s: float) -> float:
    """Estimate Modal L4 GPU cost in cents from wall-clock elapsed seconds."""
    if not math.isfinite(elapsed_s) or elapsed_s < 0.0:
        return 0.0
    return round(elapsed_s * MODAL_L4_CENTS_PER_SECOND, 4)


def clamp_duration_s(duration_s: int | float) -> int:
    """Validate finite numeric duration and clamp to ``[20, 90]`` seconds."""
    if isinstance(duration_s, bool) or not isinstance(duration_s, (int, float)):
        raise ValueError("duration_s must be a finite number")
    if not math.isfinite(float(duration_s)):
        raise ValueError("duration_s must be finite")
    return max(MIN_DURATION_S, min(MAX_DURATION_S, int(round(duration_s))))


def validate_song_id(song_id: str) -> str:
    """Validate a UUID or safe slug for use in R2 song object keys."""
    if not isinstance(song_id, str) or not song_id:
        raise ValueError("song_id must be a non-empty string")
    if song_id != song_id.strip() or "/" in song_id or "\\" in song_id or ".." in song_id:
        raise ValueError("song_id contains forbidden path characters")
    if not _SONG_ID_RE.fullmatch(song_id):
        raise ValueError("song_id contains invalid characters")
    return song_id


def validate_voice_asset_key(handle: str, key: str, label: str = "voice key") -> str:
    """Validate an R2 key is safe and scoped under ``voice/{handle}/``."""
    clean_handle = validate_handle(handle)
    clean_key = validate_r2_key(key)
    expected_prefix = f"voice/{clean_handle}/"
    if not clean_key.startswith(expected_prefix):
        raise ValueError(f"{label} must reside under {expected_prefix}")
    return clean_key


def song_asset_keys(handle: str, song_id: str) -> tuple[str, str, str]:
    """Return R2 public keys for ``(mix.opus, vocals.opus, expressions.json)``."""
    clean_handle = validate_handle(handle)
    clean_song_id = validate_song_id(song_id)
    prefix = f"songs/{clean_handle}/{clean_song_id}"
    return (
        validate_r2_key(f"{prefix}/mix.opus"),
        validate_r2_key(f"{prefix}/vocals.opus"),
        validate_r2_key(f"{prefix}/expressions.json"),
    )


def compute_octave_pitch_shift(
    source_median_f0_hz: float | None,
    target_median_f0_hz: float | None,
) -> int:
    """Compute nearest octave shift (multiple of 12 semitones, clamped to ``[-24, 24]``)."""
    if (
        source_median_f0_hz is None
        or target_median_f0_hz is None
        or not isinstance(source_median_f0_hz, (int, float))
        or not isinstance(target_median_f0_hz, (int, float))
        or isinstance(source_median_f0_hz, bool)
        or isinstance(target_median_f0_hz, bool)
    ):
        return 0
    src = float(source_median_f0_hz)
    tgt = float(target_median_f0_hz)
    if not (math.isfinite(src) and math.isfinite(tgt)) or src <= 0.0 or tgt <= 0.0:
        return 0
    octaves = round(math.log2(tgt / src))
    return max(-24, min(24, int(octaves * 12)))


def normalize_expressions_payload(
    raw_payload: dict[str, Any],
    *,
    default_fps: int = EXPRESSIONS_FPS,
    quantize_decimals: int = EXPRESSIONS_QUANTIZE_DECIMALS,
) -> dict[str, Any]:
    """Normalize ARKit-52 expression JSON into compact ``twin-core`` schema.

    Accepts either compact ``{"fps", "names", "frames": [[...]]}`` or upstream
    ``LAM_Audio2Expression`` ``{"names", "metadata": {"fps"}, "frames": [{"weights": [...]}]}``.
    """
    if not isinstance(raw_payload, dict):
        raise ValueError("expressions payload must be a JSON object")

    raw_fps = raw_payload.get("fps")
    if raw_fps is None and isinstance(raw_payload.get("metadata"), dict):
        raw_fps = raw_payload["metadata"].get("fps")
    if raw_fps is None:
        raw_fps = default_fps
    if isinstance(raw_fps, bool) or not isinstance(raw_fps, (int, float)):
        raise ValueError("expressions fps must be a positive finite number")
    fps_val = float(raw_fps)
    if not math.isfinite(fps_val) or fps_val <= 0.0:
        raise ValueError("expressions fps must be a positive finite number")
    fps_out: int | float = int(fps_val) if fps_val.is_integer() else round(fps_val, 3)

    names = raw_payload.get("names")
    if not isinstance(names, list) or len(names) != len(ARKIT_52_NAMES):
        raise ValueError(f"expressions names must contain all {len(ARKIT_52_NAMES)} canonical ARKit channels")

    remap: list[int] = []
    seen: set[int] = set()
    for col, raw_name in enumerate(names):
        if not isinstance(raw_name, str) or raw_name not in _ARKIT_INDEX:
            raise ValueError(f"expressions names[{col}] is not a canonical ARKit name: {raw_name!r}")
        canonical_idx = _ARKIT_INDEX[raw_name]
        if canonical_idx in seen:
            raise ValueError(f"duplicate ARKit channel name at names[{col}]: {raw_name!r}")
        seen.add(canonical_idx)
        remap.append(canonical_idx)

    raw_frames = raw_payload.get("frames")
    if not isinstance(raw_frames, list) or not raw_frames:
        raise ValueError("expressions frames must be a non-empty list")

    expected_cols = len(ARKIT_52_NAMES)
    frames_out: list[list[float]] = []
    for row_idx, raw_frame in enumerate(raw_frames):
        weights = raw_frame.get("weights") if isinstance(raw_frame, dict) else raw_frame
        if not isinstance(weights, list) or len(weights) != expected_cols:
            raise ValueError(f"expressions frames[{row_idx}] must contain {expected_cols} numeric weights")
        canonical_row = [0.0] * expected_cols
        for col, raw_val in enumerate(weights):
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                raise ValueError(f"expressions frames[{row_idx}][{col}] must be numeric")
            val = float(raw_val)
            if not math.isfinite(val):
                raise ValueError(f"expressions frames[{row_idx}][{col}] must be finite")
            clamped = 0.0 if val <= 0.0 else (1.0 if val >= 1.0 else val)
            rounded = round(clamped, quantize_decimals)
            canonical_row[remap[col]] = 0.0 if rounded == 0.0 else rounded
        frames_out.append(canonical_row)

    return {
        "fps": fps_out,
        "names": list(ARKIT_52_NAMES),
        "frames": frames_out,
    }


def _extract_lyric_lines(lyrics: str) -> list[str]:
    if not isinstance(lyrics, str):
        return []
    lines: list[str] = []
    for raw_line in lyrics.splitlines():
        clean = raw_line.strip()
        if not clean or _SECTION_HEADER_RE.fullmatch(clean):
            continue
        lines.append(clean)
    return lines


def _tokenize_word(text: str) -> list[str]:
    return _WORD_TOKEN_RE.findall(text.lower())


def align_lyrics_with_words(
    lyrics: str,
    words: Sequence[dict[str, Any]],
    *,
    duration_s: float,
) -> list[dict[str, Any]]:
    """Merge ``faster-whisper`` word timestamps back onto original lyrics lines monotonically."""
    lines = _extract_lyric_lines(lyrics)
    if not lines:
        return []

    max_dur = float(duration_s) if math.isfinite(float(duration_s)) and float(duration_s) > 0.0 else 0.0

    hyp_tokens: list[str] = []
    hyp_times: list[tuple[float, float]] = []
    for entry in words:
        if not isinstance(entry, dict):
            continue
        raw_word = str(entry.get("word") or "").strip()
        toks = _tokenize_word(raw_word)
        if not toks:
            continue
        raw_start = entry.get("start", entry.get("start_s"))
        raw_end = entry.get("end", entry.get("end_s"))
        if raw_start is None or raw_end is None:
            continue
        w_start = float(raw_start)
        w_end = float(raw_end)
        if not (math.isfinite(w_start) and math.isfinite(w_end)):
            continue
        w_start = max(0.0, min(max_dur, w_start)) if max_dur > 0.0 else max(0.0, w_start)
        w_end = max(w_start, min(max_dur, w_end)) if max_dur > 0.0 else max(w_start, w_end)
        for tok in toks:
            hyp_tokens.append(tok)
            hyp_times.append((w_start, w_end))

    if not hyp_tokens:
        step = max_dur / len(lines) if len(lines) else 0.0
        return [
            {
                "line": line,
                "start_s": round(idx * step, 3),
                "end_s": round((idx + 1) * step, 3),
            }
            for idx, line in enumerate(lines)
        ]

    ref_tokens: list[str] = []
    line_spans: list[tuple[int, int]] = []
    for line in lines:
        start_idx = len(ref_tokens)
        ref_tokens.extend(_tokenize_word(line))
        line_spans.append((start_idx, len(ref_tokens)))

    matcher = difflib.SequenceMatcher(None, ref_tokens, hyp_tokens, autojunk=False)
    ref_to_hyp: dict[int, int] = {}
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            ref_to_hyp[block.a + offset] = block.b + offset

    raw_anchors: list[tuple[float, float] | None] = []
    for span_start, span_end in line_spans:
        matched_indices = sorted(
            ref_to_hyp[ref_i] for ref_i in range(span_start, span_end) if ref_i in ref_to_hyp
        )
        if not matched_indices:
            raw_anchors.append(None)
            continue
        first_start = hyp_times[matched_indices[0]][0]
        last_end = max(hyp_times[idx][1] for idx in matched_indices)
        raw_anchors.append((first_start, max(first_start, last_end)))

    timings: list[dict[str, Any]] = []
    prev_end = 0.0
    idx = 0
    total_lines = len(lines)
    while idx < total_lines:
        anchor = raw_anchors[idx]
        if anchor is not None:
            start_s = max(prev_end, min(max_dur, anchor[0]))
            end_s = max(start_s, min(max_dur, anchor[1]))
            timings.append(
                {
                    "line": lines[idx],
                    "start_s": round(start_s, 3),
                    "end_s": round(end_s, 3),
                }
            )
            prev_end = end_s
            idx += 1
            continue

        run_end = idx
        while run_end < total_lines and raw_anchors[run_end] is None:
            run_end += 1

        next_start = max_dur
        if run_end < total_lines and raw_anchors[run_end] is not None:
            candidate = raw_anchors[run_end][0]  # type: ignore[index]
            next_start = max(prev_end, min(max_dur, candidate))

        run_len = run_end - idx
        span = max(0.0, next_start - prev_end)
        step = span / run_len if run_len > 0 else 0.0
        for offset in range(run_len):
            seg_start = prev_end + offset * step
            seg_end = prev_end + (offset + 1) * step
            timings.append(
                {
                    "line": lines[idx + offset],
                    "start_s": round(seg_start, 3),
                    "end_s": round(max(seg_start, seg_end), 3),
                }
            )
        prev_end = next_start
        idx = run_end

    return timings


def build_mix_command(
    vocals_wav: Path,
    instrumental_wav: Path,
    out_opus: Path,
    duration_s: int,
    *,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build ffmpeg command mixing vocals + accompaniment with compression and -14 LUFS."""
    filter_complex = (
        f"[0:a]aresample={AUDIO_SAMPLE_RATE},aformat=channel_layouts=stereo,"
        f"acompressor=threshold=-18dB:ratio=3:attack=5:release=60,"
        f"apad,atrim=0:{duration_s},asetpts=PTS-STARTPTS[vox];"
        f"[1:a]aresample={AUDIO_SAMPLE_RATE},aformat=channel_layouts=stereo,"
        f"apad,atrim=0:{duration_s},asetpts=PTS-STARTPTS[inst];"
        "[vox][inst]amix=inputs=2:duration=first:normalize=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[out]"
    )
    return [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(vocals_wav),
        "-i",
        str(instrumental_wav),
        "-filter_complex",
        filter_complex,
        "-map",
        "[out]",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-ac",
        "2",
        "-c:a",
        "libopus",
        "-b:a",
        MIX_OPUS_BITRATE,
        "-application",
        "audio",
        "-vbr",
        "on",
        "-f",
        "ogg",
        str(out_opus),
    ]


def build_vocals_opus_command(
    vocals_wav: Path,
    out_opus: Path,
    duration_s: int,
    *,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build ffmpeg command encoding 64 kbps mono vocals.opus normalized to -14 LUFS."""
    audio_filter = (
        f"acompressor=threshold=-18dB:ratio=3:attack=5:release=60,"
        f"apad,atrim=0:{duration_s},"
        "loudnorm=I=-14:TP=-1.5:LRA=11"
    )
    return [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(vocals_wav),
        "-af",
        audio_filter,
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-ac",
        "1",
        "-c:a",
        "libopus",
        "-b:a",
        VOCALS_OPUS_BITRATE,
        "-application",
        "audio",
        "-vbr",
        "on",
        "-f",
        "ogg",
        str(out_opus),
    ]


def build_ace_step_script() -> str:
    """Return headless ACE-Step-1.5 generation wrapper invoked inside `/opt/ace-step`."""
    return """
import json
import sys
from pathlib import Path

from acestep.handler import AceStepHandler
from acestep.inference import GenerationConfig, GenerationParams, generate_music
from acestep.llm_inference import LLMHandler

payload_path, save_dir_s = sys.argv[1:3]
req = json.loads(Path(payload_path).read_text(encoding="utf-8"))
save_dir = Path(save_dir_s)
save_dir.mkdir(parents=True, exist_ok=True)

dit_handler = AceStepHandler()
init_res = dit_handler.initialize_service(
    project_root=str(Path.cwd()),
    config_path="acestep-v15-turbo",
    device="cuda",
)
print("ACE_STEP_INIT:", repr(init_res), flush=True)
if isinstance(init_res, tuple) and len(init_res) >= 2 and not init_res[1]:
    raise RuntimeError(f"ACE-Step-1.5 initialize_service failed: {init_res[0]}")

llm_handler = LLMHandler()

params = GenerationParams(
    caption=req["style_tags"],
    lyrics=req["lyrics"],
    duration=float(req["duration_s"]),
    vocal_language="en",
    inference_steps=8,
    thinking=False,
    use_cot_metas=False,
    use_cot_caption=False,
    use_cot_language=False,
)
config = GenerationConfig(batch_size=1, audio_format="wav")
result = generate_music(dit_handler, llm_handler, params, config, save_dir=str(save_dir))
if not getattr(result, "success", True) or not result.audios:
    status_msg = getattr(result, "status_message", "")
    err_msg = getattr(result, "error", "")
    raise RuntimeError(
        f"ACE-Step-1.5 returned no generated audio files "
        f"(success={getattr(result, 'success', None)}, error={err_msg!r}, status={status_msg!r})"
    )
print(result.audios[0]["path"])
""".lstrip()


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
        logger.error(
            "Subprocess failed rc=%s cmd=%s stdout=%s stderr=%s",
            proc.returncode,
            cmd[0],
            proc.stdout[-1000:],
            proc.stderr[-2000:],
        )
        raise RuntimeError(f"Singing command failed: {cmd[0]} (exit {proc.returncode})")
    return proc


def _default_composer(lyrics: str, style_tags: str, duration_s: int, out_wav: Path) -> None:
    """Run pinned `ACE-Music/ACE-Step-1.5` wrapper and resample output to 48 kHz stereo WAV."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    save_dir = out_wav.parent / "ace_step_out"
    req_path = out_wav.parent / "ace_step_req.json"
    wrapper_path = out_wav.parent / "_run_ace_step.py"
    req_path.write_text(
        json.dumps({"lyrics": lyrics, "style_tags": style_tags, "duration_s": duration_s}),
        encoding="utf-8",
    )
    wrapper_path.write_text(build_ace_step_script(), encoding="utf-8")

    proc = _default_runner(["python", str(wrapper_path), str(req_path), str(save_dir)], cwd=Path(ACE_STEP_ROOT_DIR))
    generated_line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    generated_path = Path(generated_line) if generated_line else None
    if generated_path is None or not generated_path.is_file():
        wavs = sorted(save_dir.rglob("*.wav"))
        if not wavs:
            raise RuntimeError("ACE-Step-1.5 did not write a WAV file")
        generated_path = wavs[0]

    _default_runner(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(generated_path),
            "-ar",
            str(AUDIO_SAMPLE_RATE),
            "-ac",
            "2",
            str(out_wav),
        ],
        None,
    )


def _default_f0_estimator(audio_path: Path) -> float | None:
    """Estimate median voiced f0 (Hz) via lazy `librosa.yin`; returns None if unavailable."""
    try:
        import librosa  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        y, sr = librosa.load(str(audio_path), sr=16000, mono=True)
        f0 = librosa.yin(y, fmin=55, fmax=1100, sr=sr)
        voiced = f0[np.isfinite(f0) & (f0 > 55) & (f0 < 1100)]
        if voiced.size == 0:
            return None
        return float(np.median(voiced))
    except Exception:
        logger.warning("Median f0 estimation failed for %s; defaulting pitch shift to 0", audio_path.name)
        return None


def _ensure_lam_a2e_assets(
    lam_dir: Path,
    weights_dir: Path,
    *,
    volume: Any | None = None,
) -> Path:
    """Download & cache `3DAIGC/LAM_audio2exp` assets/checkpoint into `weights_dir/lam_a2e`."""
    import tarfile

    cache_root = weights_dir / "lam_a2e"
    sentinel = cache_root / ".ready"
    candidates = [
        cache_root / "pretrained_models" / "lam_audio2exp_streaming.tar",
        cache_root / "lam_audio2exp_streaming.tar",
        lam_dir / LAM_A2E_DEFAULT_WEIGHT,
    ]
    existing = next((p for p in candidates if p.is_file()), None)
    if existing is None or not sentinel.exists():
        from huggingface_hub import hf_hub_download  # type: ignore[import-not-found]

        cache_root.mkdir(parents=True, exist_ok=True)
        for tar_name in ("LAM_audio2exp_assets.tar", "LAM_audio2exp_streaming.tar"):
            logger.info("Downloading %s from 3DAIGC/LAM_audio2exp...", tar_name)
            archive = Path(hf_hub_download(repo_id="3DAIGC/LAM_audio2exp", filename=tar_name))
            with tarfile.open(archive, "r:*") as tf:
                tf.extractall(path=cache_root, filter="data")
        sentinel.write_text("ok\n", encoding="utf-8")
        if volume is not None and callable(getattr(volume, "commit", None)):
            volume.commit()

    # Symlink extracted assets/pretrained_models dirs into lam_dir if present
    for sub in ("assets", "pretrained_models"):
        src = cache_root / sub
        dst = lam_dir / sub
        if src.is_dir() and not dst.exists():
            dst.symlink_to(src)

    found = next(
        (
            p
            for p in (
                cache_root / "pretrained_models" / "lam_audio2exp_streaming.tar",
                lam_dir / LAM_A2E_DEFAULT_WEIGHT,
                *sorted(cache_root.rglob("*.pth")),
                *sorted(cache_root.rglob("lam_audio2exp_streaming.tar")),
            )
            if p.is_file()
        ),
        None,
    )
    if found is None:
        raise FileNotFoundError(
            f"LAM_Audio2Expression checkpoint not found after extracting into {cache_root}"
        )
    return found


def _patch_lam_a2e_wav2vec(lam_dir: Path) -> None:
    """Force eager attention in LAM_Audio2Expression Wav2Vec2Model under transformers>=4.51."""
    wav2vec_py = lam_dir / "models" / "encoder" / "wav2vec.py"
    if not wav2vec_py.is_file():
        return
    src = wav2vec_py.read_text(encoding="utf-8")
    needle = "        self.config.output_attentions = True"
    replacement = (
        "        self.config._attn_implementation = 'eager'\n"
        "        self.config.output_attentions = True"
    )
    if needle in src and "_attn_implementation = 'eager'" not in src:
        wav2vec_py.write_text(src.replace(needle, replacement, 1), encoding="utf-8")


def _default_expression_runner(
    vocals_wav: Path,
    out_json: Path,
    weights_dir: Path,
    *,
    volume: Any | None = None,
) -> None:
    """Run pinned `aigc3d/LAM_Audio2Expression` headless inference on converted vocals."""
    lam_dir = Path(LAM_A2E_ROOT_DIR)
    save_dir = out_json.parent / "lam_a2e_run"
    save_dir.mkdir(parents=True, exist_ok=True)
    _patch_lam_a2e_wav2vec(lam_dir)
    weight_path = _ensure_lam_a2e_assets(lam_dir, weights_dir, volume=volume)
    _default_runner(
        [
            "python",
            "inference.py",
            "--config-file",
            LAM_A2E_CONFIG_PATH,
            "--options",
            f"save_path={save_dir}",
            f"save_json_path={out_json}",
            f"weight={weight_path}",
            f"audio_input={vocals_wav}",
            f"fps={EXPRESSIONS_FPS}",
            "ex_vol=False",
        ],
        cwd=lam_dir,
    )


def _default_word_transcriber(vocals_wav: Path) -> list[dict[str, Any]]:
    """Transcribe word timestamps via lazy `SYSTRAN/faster-whisper` (`small`, MIT)."""
    import ctypes
    import site

    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    # Preload pip-installed CUDA 12 libs (cublas/cudnn) if present so ctranslate2 finds libcublas.so.12.
    for sp in site.getsitepackages():
        for lib_glob in ("nvidia/cublas/lib/libcublas.so.12", "nvidia/cudnn/lib/libcudnn.so.9"):
            cand = Path(sp) / lib_glob
            if cand.is_file():
                try:
                    ctypes.CDLL(str(cand), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass

    try:
        model = WhisperModel(WHISPER_MODEL_SIZE, device="cuda", compute_type="float16")
        segments, _info = model.transcribe(str(vocals_wav), word_timestamps=True)
        seg_list = list(segments)
    except RuntimeError as exc:
        logger.warning("faster-whisper CUDA failed (%s); falling back to CPU int8", exc)
        model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")
        segments, _info = model.transcribe(str(vocals_wav), word_timestamps=True)
        seg_list = list(segments)

    words: list[dict[str, Any]] = []
    for seg in seg_list:
        for word in getattr(seg, "words", None) or ():
            words.append({"word": word.word, "start": float(word.start), "end": float(word.end)})
    return words


def _emit_webhook(
    webhook_fn: WebhookFn | None,
    webhook_base_url: str | None,
    path: str,
    body: dict[str, Any],
) -> None:
    if webhook_fn is None or not webhook_base_url:
        return
    webhook_fn(f"{webhook_base_url.rstrip('/')}{path}", body)


def run_sing_pipeline(
    job_id: str,
    song_id: str,
    handle: str,
    lyrics: str,
    style_tags: str,
    duration_s: int,
    rvc_key: str | None = None,
    seed_vc_ref_key: str | None = None,
    *,
    rvc_index_key: str | None = None,
    target_median_f0_hz: float | None = None,
    webhook_base_url: str | None = None,
    r2: R2Client | None = None,
    composer: ComposerFn | None = None,
    runner: RunnerFn | None = None,
    expression_runner: ExpressionRunnerFn | None = None,
    word_transcriber: WordTranscriberFn | None = None,
    f0_estimator: F0EstimatorFn | None = None,
    webhook_fn: WebhookFn | None = None,
    volume: Any | None = None,
    workdir: Path | None = None,
    weights_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute compose -> separate -> convert -> mix -> animate -> align -> upload -> webhook."""
    t_start = time.monotonic()

    clean_handle = validate_handle(handle)
    clean_song_id = validate_song_id(song_id)
    clamped_duration_s = clamp_duration_s(duration_s)
    mix_key, vocals_key, expressions_key = song_asset_keys(clean_handle, clean_song_id)

    clean_rvc_key = (
        validate_voice_asset_key(clean_handle, rvc_key, "rvc_key") if rvc_key is not None else None
    )
    clean_rvc_index_key = (
        validate_voice_asset_key(clean_handle, rvc_index_key, "rvc_index_key")
        if rvc_index_key is not None
        else None
    )
    clean_seed_vc_ref_key = (
        validate_voice_asset_key(clean_handle, seed_vc_ref_key, "seed_vc_ref_key")
        if seed_vc_ref_key is not None
        else None
    )

    clean_target_f0_hz: float | None = None
    if target_median_f0_hz is not None:
        if (
            isinstance(target_median_f0_hz, bool)
            or not isinstance(target_median_f0_hz, (int, float))
            or not math.isfinite(float(target_median_f0_hz))
            or float(target_median_f0_hz) <= 0.0
        ):
            raise ValueError("target_median_f0_hz must be a finite positive number")
        clean_target_f0_hz = float(target_median_f0_hz)

    resolved_webhook_url = (
        webhook_base_url.strip()
        if isinstance(webhook_base_url, str) and webhook_base_url.strip()
        else (
            os.environ.get("BACKEND_PUBLIC_URL", "").strip()
            or os.environ.get("API_BASE_URL", "").strip()
            or None
        )
    )

    storage = r2 if r2 is not None else R2Client()
    compose = composer if composer is not None else _default_composer
    exec_runner = runner if runner is not None else _default_runner
    animate = expression_runner if expression_runner is not None else _default_expression_runner
    transcribe_words = word_transcriber if word_transcriber is not None else _default_word_transcriber
    estimate_f0 = f0_estimator if f0_estimator is not None else _default_f0_estimator
    hook = webhook_fn if webhook_fn is not None else post_webhook
    resolved_weights_dir = Path(weights_dir) if weights_dir is not None else Path(WEIGHTS_MOUNT_PATH)

    def _report_stage(stage: str, partial: dict[str, Any] | None = None) -> None:
        body: dict[str, Any] = {"stage": stage, "progress": STAGE_PROGRESS[stage]}
        if partial is not None:
            body["partial"] = partial
        _emit_webhook(hook, resolved_webhook_url, f"/internal/jobs/{job_id}/progress", body)

    def _report_failure(error_code: str) -> None:
        elapsed_s = time.monotonic() - t_start
        _emit_webhook(
            hook,
            resolved_webhook_url,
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
    root_dir = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="parame-sing-"))
    root_dir.mkdir(parents=True, exist_ok=True)
    failure_code = "sing_failed"

    try:
        # 1. Composing (ACE-Step-1.5, duration clamped to 20..90s)
        _report_stage("composing", {"duration_s": clamped_duration_s})
        failure_code = "sing_compose_failed"
        raw_song_wav = root_dir / "raw_song.wav"
        compose(lyrics, style_tags, clamped_duration_s, raw_song_wav)
        if not raw_song_wav.is_file() or raw_song_wav.stat().st_size == 0:
            raise RuntimeError("ACE-Step-1.5 did not produce a non-empty raw_song.wav")

        # 2. Separating (Demucs htdemucs --two-stems=vocals)
        _report_stage("separating")
        failure_code = "sing_separate_failed"
        sep_dir = root_dir / "demucs_out"
        exec_runner(
            [
                DEMUCS_BIN,
                "-n",
                DEMUCS_MODEL,
                "--two-stems=vocals",
                "-o",
                str(sep_dir),
                str(raw_song_wav),
            ],
            None,
        )
        stem_dir = sep_dir / DEMUCS_MODEL / raw_song_wav.stem
        vocals_wav = stem_dir / "vocals.wav"
        no_vocals_wav = stem_dir / "no_vocals.wav"
        if not (vocals_wav.is_file() and vocals_wav.stat().st_size > 0):
            raise RuntimeError("Demucs did not produce vocals.wav")
        if not (no_vocals_wav.is_file() and no_vocals_wav.stat().st_size > 0):
            raise RuntimeError("Demucs did not produce no_vocals.wav")

        # 3. Converting (Applio RVC primary; isolated GPL-3.0 seed-vc subprocess fallback)
        _report_stage("converting")
        failure_code = "sing_convert_failed"
        converted_vocals_wav = root_dir / "converted_vocals.wav"
        rvc_pth_path = root_dir / "rvc_model.pth"
        rvc_index_path = root_dir / "added.index"
        seed_vc_ref_path = root_dir / "seed_vc_ref.wav"

        has_rvc = False
        if clean_rvc_key is not None:
            has_rvc = storage.download_file(storage.private_bucket, clean_rvc_key, rvc_pth_path)

        converter_used: str
        pitch_shift = 0
        if has_rvc:
            converter_used = "applio_rvc"
            inferred_index_key = clean_rvc_index_key or f"{clean_rvc_key.rsplit('/', 1)[0]}/added.index"
            has_index = storage.download_file(storage.private_bucket, inferred_index_key, rvc_index_path)

            src_f0 = estimate_f0(vocals_wav)
            tgt_f0: float | None = clean_target_f0_hz
            if tgt_f0 is None and clean_seed_vc_ref_key is not None:
                if storage.download_file(storage.private_bucket, clean_seed_vc_ref_key, seed_vc_ref_path):
                    tgt_f0 = estimate_f0(seed_vc_ref_path)
            elif tgt_f0 is None:
                for probe_name in ("sing_ref.wav", "ref_1.wav"):
                    probe_key = validate_r2_key(f"voice/{clean_handle}/refs/{probe_name}")
                    probe_path = root_dir / f"f0_probe_{probe_name}"
                    if storage.download_file(storage.private_bucket, probe_key, probe_path):
                        tgt_f0 = estimate_f0(probe_path)
                        break
            pitch_shift = compute_octave_pitch_shift(src_f0, tgt_f0)

            # Applio core.py `infer` declares --index-path as required=True in Click at
            # pinned SHA f6d1a022940899db60174b05acac7970300cfdee; pass "" when absent.
            exec_runner(
                [
                    "python",
                    APPLIO_CORE_PATH,
                    "infer",
                    "--input-path",
                    str(vocals_wav),
                    "--output-path",
                    str(converted_vocals_wav),
                    "--pth-path",
                    str(rvc_pth_path),
                    "--index-path",
                    str(rvc_index_path) if has_index else "",
                    "--pitch",
                    str(pitch_shift),
                    "--f0-method",
                    "rmvpe",
                    "--export-format",
                    "WAV",
                    "--embedder-model",
                    "contentvec",
                ],
                Path(APPLIO_ROOT_DIR),
            )
        elif clean_seed_vc_ref_key is not None and storage.download_file(
            storage.private_bucket, clean_seed_vc_ref_key, seed_vc_ref_path
        ):
            converter_used = "seed_vc"
            seed_out_dir = root_dir / "seed_vc_out"
            seed_out_dir.mkdir(parents=True, exist_ok=True)
            # Isolated GPL-3.0 subprocess inside /opt/seed-vc-venv; never imported directly.
            exec_runner(
                [
                    SEED_VC_PYTHON_BIN,
                    SEED_VC_INFERENCE_SCRIPT,
                    "--source",
                    str(vocals_wav),
                    "--target",
                    str(seed_vc_ref_path),
                    "--output",
                    str(seed_out_dir),
                    "--f0-condition",
                    "true",
                    "--auto-f0-adjust",
                    "true",
                    "--semi-tone-shift",
                    "0",
                    "--fp16",
                    "true",
                ],
                Path(SEED_VC_ROOT_DIR),
            )
            generated_wavs = sorted(seed_out_dir.glob("vc_*.wav")) or sorted(seed_out_dir.glob("*.wav"))
            if not generated_wavs:
                raise RuntimeError("seed-vc subprocess did not produce a converted WAV file")
            shutil.copy2(generated_wavs[0], converted_vocals_wav)
        elif clean_rvc_key is None and clean_seed_vc_ref_key is None:
            converter_used = "ace_step_original"
            logger.info(
                "No custom voice model configured for handle=%s; keeping ACE-Step sung vocals directly",
                clean_handle,
            )
            shutil.copy2(vocals_wav, converted_vocals_wav)
        else:
            failure_code = "converter_model_missing"
            raise FileNotFoundError("Neither RVC model nor seed-vc reference audio was found in R2")

        if not (converted_vocals_wav.is_file() and converted_vocals_wav.stat().st_size > 0):
            raise RuntimeError("Voice conversion did not produce converted_vocals.wav")

        # 4. Mixing (time-align, light compression, -14 LUFS loudnorm, encode Opus)
        _report_stage("mixing", {"converter_used": converter_used, "pitch_shift_semitones": pitch_shift})
        failure_code = "sing_mix_failed"
        mix_opus_path = root_dir / "mix.opus"
        vocals_opus_path = root_dir / "vocals.opus"
        exec_runner(build_mix_command(converted_vocals_wav, no_vocals_wav, mix_opus_path, clamped_duration_s), None)
        exec_runner(build_vocals_opus_command(converted_vocals_wav, vocals_opus_path, clamped_duration_s), None)
        if not (mix_opus_path.is_file() and mix_opus_path.stat().st_size > 0):
            raise RuntimeError("ffmpeg did not produce mix.opus")
        if not (vocals_opus_path.is_file() and vocals_opus_path.stat().st_size > 0):
            raise RuntimeError("ffmpeg did not produce vocals.opus")

        # 5. Animating (LAM_Audio2Expression -> compact ARKit-52 expressions.json)
        _report_stage("animating")
        failure_code = "sing_animate_failed"
        raw_expr_path = root_dir / "expressions_raw.json"
        if expression_runner is None:
            _default_expression_runner(
                converted_vocals_wav,
                raw_expr_path,
                resolved_weights_dir,
                volume=volume,
            )
        else:
            animate(converted_vocals_wav, raw_expr_path, resolved_weights_dir)
        if not raw_expr_path.is_file():
            raise RuntimeError("LAM_Audio2Expression did not produce expressions JSON")
        raw_expr_payload = json.loads(raw_expr_path.read_text(encoding="utf-8"))
        normalized_expr = normalize_expressions_payload(raw_expr_payload)
        expressions_bytes = json.dumps(
            normalized_expr,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

        # 6. Aligning (faster-whisper small word timestamps -> original lyrics lines)
        _report_stage("aligning")
        failure_code = "sing_align_failed"
        raw_words = transcribe_words(converted_vocals_wav)
        lyric_timings = align_lyrics_with_words(lyrics, raw_words, duration_s=float(clamped_duration_s))

        # 7. Upload immutable outputs to parame-public
        _report_stage("uploading")
        failure_code = "sing_upload_failed"
        storage.put_bytes(
            storage.public_bucket,
            mix_key,
            mix_opus_path.read_bytes(),
            content_type=OPUS_MEDIA_TYPE,
            cache_control=IMMUTABLE_CACHE_CONTROL,
        )
        storage.put_bytes(
            storage.public_bucket,
            vocals_key,
            vocals_opus_path.read_bytes(),
            content_type=OPUS_MEDIA_TYPE,
            cache_control=IMMUTABLE_CACHE_CONTROL,
        )
        storage.put_bytes(
            storage.public_bucket,
            expressions_key,
            expressions_bytes,
            content_type="application/json",
            cache_control=IMMUTABLE_CACHE_CONTROL,
        )

        elapsed_s = round(time.monotonic() - t_start, 3)
        est_cost_cents = estimate_modal_l4_cost_cents(elapsed_s)
        result: dict[str, Any] = {
            "song_id": clean_song_id,
            "handle": clean_handle,
            "mix_key": mix_key,
            "vocals_key": vocals_key,
            "expressions_key": expressions_key,
            "lyric_timings": lyric_timings,
            "duration_s": clamped_duration_s,
            "expressions_fps": normalized_expr["fps"],
            "expression_frames": len(normalized_expr["frames"]),
            "expressions_bytes": len(expressions_bytes),
            "converter_used": converter_used,
            "pitch_shift_semitones": pitch_shift,
            "build_s": elapsed_s,
            "elapsed_s": elapsed_s,
            "est_cost_cents": est_cost_cents,
        }

        _report_stage("done", {"converter_used": converter_used, "duration_s": clamped_duration_s})
        _emit_webhook(
            hook,
            resolved_webhook_url,
            f"/internal/jobs/{job_id}/complete",
            {
                "status": "completed",
                "provider": "modal",
                "units": elapsed_s,
                "est_cost_cents": est_cost_cents,
                "result": result,
            },
        )
        return result
    except Exception:
        _report_failure(failure_code)
        raise
    finally:
        if owns_tmp:
            shutil.rmtree(root_dir, ignore_errors=True)


def sing_image(modal_mod: Any):
    """Build Modal L4 image for singing pipeline with GPL-3.0 `seed-vc` isolated in its own venv."""
    return (
        modal_mod.Image.debian_slim(python_version="3.11")
        .apt_install("git", "ffmpeg", "libsndfile1", "python3-venv", "build-essential")
        .run_commands(
            # MIT: ACE-Music/ACE-Step-1.5 (install bundled local nano-vllm first, cu128 PyTorch index)
            f"git clone {ACE_STEP_REPO_URL} {ACE_STEP_ROOT_DIR}",
            f"git -C {ACE_STEP_ROOT_DIR} checkout {ACE_STEP_COMMIT_SHA}",
            f"pip install --no-cache-dir {ACE_STEP_ROOT_DIR}/acestep/third_parts/nano-vllm",
            f"pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cu128 {ACE_STEP_ROOT_DIR}",
            # MIT: facebookresearch/demucs
            f"git clone {DEMUCS_REPO_URL} /opt/demucs",
            f"git -C /opt/demucs checkout {DEMUCS_COMMIT_SHA}",
            "pip install --no-cache-dir /opt/demucs",
            # MIT: IAHispano/Applio (same pinned SHA as gpu/train_voice.py)
            f"git clone {APPLIO_REPO_URL} /opt/applio",
            f"git -C /opt/applio checkout {APPLIO_COMMIT_SHA}",
            "pip install --no-cache-dir -r /opt/applio/requirements.txt",
            # GPL-3.0 (archived late 2025): Plachtaa/seed-vc isolated in /opt/seed-vc-venv
            f"git clone {SEED_VC_REPO_URL} {SEED_VC_ROOT_DIR}",
            f"git -C {SEED_VC_ROOT_DIR} checkout {SEED_VC_COMMIT_SHA}",
            "python3 -m venv /opt/seed-vc-venv",
            f"/opt/seed-vc-venv/bin/pip install --no-cache-dir -r {SEED_VC_ROOT_DIR}/requirements.txt",
            # Apache-2.0: aigc3d/LAM_Audio2Expression
            f"git clone {LAM_A2E_REPO_URL} {LAM_A2E_ROOT_DIR}",
            f"git -C {LAM_A2E_ROOT_DIR} checkout {LAM_A2E_COMMIT_SHA}",
            f"pip install --no-cache-dir -r {LAM_A2E_ROOT_DIR}/requirements.txt",
            # MIT: SYSTRAN/faster-whisper
            f"git clone {FASTER_WHISPER_REPO_URL} /opt/faster-whisper",
            f"git -C /opt/faster-whisper checkout {FASTER_WHISPER_COMMIT_SHA}",
            "pip install --no-cache-dir /opt/faster-whisper boto3 httpx librosa",
        )
        .run_commands(
            # Force matching cu128 builds so later packages cannot mix PyTorch cu130 with torchvision cu128.
            "pip install --no-cache-dir --force-reinstall --index-url https://download.pytorch.org/whl/cu128 'torch>=2.7,<2.9' 'torchvision>=0.22,<0.24' 'torchaudio>=2.7,<2.9'",
            "python -c \"import torch, torchvision, torchaudio; print('TORCH_OK', torch.__version__, torchvision.__version__, torchaudio.__version__, torch.version.cuda)\"",
        )
        .run_commands(
            # LAM_Audio2Expression pins transformers==4.36.2, which breaks ACE-Step-1.5 (requires >=4.51,<4.58).
            "pip install --no-cache-dir 'transformers>=4.51.0,<4.58.0'",
            "python -c \"from transformers.configuration_utils import layer_type_validation; from acestep.models.common.configuration_acestep_v15 import AceStepConfig; from transformers import Wav2Vec2Model; print('TRANSFORMERS_OK', __import__('transformers').__version__)\"",
        )
        .add_local_python_source("gpu")
    )


def register_sing_fn(app: Any, modal_mod: Any, weights_volume: Any, secret: Any):
    """Register the `sing` L4 Modal function on the given Modal App."""
    image = sing_image(modal_mod)

    @app.function(
        image=image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[secret],
        **SING_RESOURCE_CONFIG,
    )
    def sing(
        job_id: str,
        song_id: str,
        handle: str,
        lyrics: str,
        style_tags: str,
        duration_s: int,
        rvc_key: str | None = None,
        seed_vc_ref_key: str | None = None,
        target_median_f0_hz: float | None = None,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return run_sing_pipeline(
            job_id=job_id,
            song_id=song_id,
            handle=handle,
            lyrics=lyrics,
            style_tags=style_tags,
            duration_s=duration_s,
            rvc_key=rvc_key,
            seed_vc_ref_key=seed_vc_ref_key,
            target_median_f0_hz=target_median_f0_hz,
            webhook_base_url=webhook_base_url,
            volume=weights_volume,
        )

    return sing
