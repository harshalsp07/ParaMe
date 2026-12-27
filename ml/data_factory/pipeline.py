"""Resumable Phase 1 Teacher Pseudo-Label Factory runner (shard manifest + Drive/HF + CU watchdog).

Tracks:
1. Speaking audio -> Audio2Face-3D v3.0 (HF ONNX + GPU normal-eq blendshape solver, zero Audio2Emotion)
   + corpus labels / Apache-2.0 SER (Expresso, CREMA-D, RAVDESS, Indian-English NPTEL).
2. Speaking talking-head video -> Hybrid A2F-3D v3.0 mouth/expression + MediaPipe Face Landmarker
   real 60 FPS head pose (YXZ rad), gaze (deg), and blinks (HDTF).
3. Active Listening ($m=1$) dyadic pairs -> Meta Seamless Interaction WebDataset tar archives pairing
   participant A's speech audio with participant B's real listening video (MediaPipe nods/brows/smiles/gaze)
   and ground-truth VAD/EoT/backchannel cues.
"""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from ml.colab.sync import HFHubSync, ShardManifest, send_webhook
from ml.colab.watchdog import CUBudgetWatchdog
from ml.data_factory.a2f_teacher import Audio2FaceV3Teacher
from ml.data_factory.alignment import (
    QualityFilterConfig,
    RejectionTracker,
    check_clip_quality,
    resample_sequence_to_fps,
)
from ml.data_factory.companion_labels import compute_companion_labels_from_audio, intervals_to_vad_mask
from ml.data_factory.contracts import assert_license_permitted
from ml.data_factory.emotion import Apache2EmotionClassifier, map_emotion_label, parse_ravdess_emotion
from ml.data_factory.mediapipe_teacher import MediaPipePoseTeacher
from ml.data_factory.schema import DyadicSample, SAMPLE_RATE, TARGET_FPS, write_parquet_shard
from ml.data_factory.synthetic_smoke import generate_smoke_samples

logger = logging.getLogger(__name__)


def _load_audio_16k_mono(audio_obj: Any, orig_sr: int | None = None) -> np.ndarray:
    from scipy.signal import resample_poly

    arr = np.asarray(audio_obj, dtype=np.float32)
    if arr.size == 0:
        return np.zeros(0, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1 if arr.shape[1] <= 8 else 0)
    if orig_sr and int(orig_sr) != SAMPLE_RATE:
        sr = int(orig_sr)
        g = int(np.gcd(sr, SAMPLE_RATE))
        arr = resample_poly(arr, SAMPLE_RATE // g, sr // g).astype(np.float32)
    peak = float(np.max(np.abs(arr))) if arr.size else 0.0
    if peak > 0.99:
        arr = arr * (0.95 / peak)
    return arr.astype(np.float32)


def _decode_hf_audio_field(audio_field: Any) -> np.ndarray:
    """Decode HF datasets audio row across datasets 2.x-5.x (dict array, raw bytes, or AudioDecoder)."""
    if audio_field is None:
        return np.zeros(0, dtype=np.float32)
    if isinstance(audio_field, dict):
        if audio_field.get("bytes"):
            import soundfile as sf
            arr, sr = sf.read(io.BytesIO(audio_field["bytes"]), dtype="float32")
            return _load_audio_16k_mono(arr, sr)
        if audio_field.get("array") is not None and len(audio_field.get("array", [])) > 0:
            return _load_audio_16k_mono(audio_field["array"], audio_field.get("sampling_rate"))
        if audio_field.get("path") and Path(audio_field["path"]).exists():
            import soundfile as sf
            arr, sr = sf.read(audio_field["path"], dtype="float32")
            return _load_audio_16k_mono(arr, sr)
        return np.zeros(0, dtype=np.float32)
    # datasets 4.x/5.x torchcodec AudioDecoder
    try:
        arr = audio_field["array"]
        sr = audio_field["sampling_rate"]
        return _load_audio_16k_mono(arr, sr)
    except Exception:
        pass
    if hasattr(audio_field, "get_all_samples"):
        samples = audio_field.get_all_samples()
        data = samples.data.cpu().numpy() if hasattr(samples.data, "cpu") else np.asarray(samples.data)
        if data.ndim == 2:
            data = data.mean(axis=0)
        return _load_audio_16k_mono(data, int(samples.sample_rate))
    raise TypeError(f"Unsupported HF audio field type: {type(audio_field).__name__}")


def _extract_audio_from_video_ffmpeg(video_path: Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    import soundfile as sf

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(video_path),
                "-vn", "-ac", "1", "-ar", str(sample_rate),
                "-f", "wav", str(wav_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wav, sr = sf.read(str(wav_path), dtype="float32")
        return _load_audio_16k_mono(wav, sr)
    finally:
        wav_path.unlink(missing_ok=True)


def _ensure_mediapipe_asset(asset_path: Path) -> Path:
    if asset_path.exists() and asset_path.stat().st_size > 100_000:
        return asset_path
    import urllib.request

    url = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(url, str(asset_path))
    return asset_path


def _match_seq_len(arr: np.ndarray, target_frames: int) -> np.ndarray:
    if arr.shape[0] == target_frames:
        return arr.astype(np.float32)
    if arr.shape[0] == 0:
        return np.zeros((target_frames, *arr.shape[1:]), dtype=np.float32)
    return resample_sequence_to_fps(arr, src_fps=float(TARGET_FPS), target_fps=float(TARGET_FPS), target_frames=target_frames, method="linear")


def _build_speaking_sample(
    sample_id: str,
    corpus: str,
    wav_16k: np.ndarray,
    emo_vec: np.ndarray,
    pred: dict[str, np.ndarray],
    *,
    neck_pose: np.ndarray | None = None,
    gaze_override: np.ndarray | None = None,
    blink_override: np.ndarray | None = None,
) -> DyadicSample:
    bs = pred["blendshapes"]
    t = bs.shape[0]
    neck = _match_seq_len(neck_pose, t) if neck_pose is not None else np.zeros((t, 3), dtype=np.float32)
    gaze = _match_seq_len(gaze_override, t) if gaze_override is not None else pred["gaze_offset"]
    blink = _match_seq_len(blink_override, t) if blink_override is not None else pred["blink_micro"]
    vad, eot, bc = compute_companion_labels_from_audio(wav_16k, t, sample_rate=SAMPLE_RATE, fps=TARGET_FPS)
    return DyadicSample(
        sample_id=sample_id,
        corpus=corpus,
        audio_16k=wav_16k,
        blendshapes=np.clip(bs, 0.0, 1.0),
        neck_pose=neck,
        gaze_offset=gaze,
        blink_micro=np.clip(blink, 0.0, 1.0),
        emotion=emo_vec.astype(np.float32),
        mode=0,
        valid_mask=np.ones(t, dtype=np.float32),
        vad_label=vad,
        eot_label=eot,
        backchannel_label=bc,
    )


def _finalize_bucket(
    shard_id: str,
    samples: list[DyadicSample],
    shards_dir: Path,
    manifest: ShardManifest,
    rejection_log: RejectionTracker,
    meta: dict[str, Any],
) -> bool:
    if not samples:
        manifest.mark_failed(shard_id, "all_clips_rejected")
        return False
    out_path = shards_dir / f"{shard_id}.parquet"
    write_parquet_shard(samples, out_path)
    manifest.finalize_shard(
        shard_id,
        out_path,
        f"shards/{shard_id}.parquet",
        stats={"num_clips": len(samples), **meta, "quality": rejection_log.summary()},
    )
    logger.info("Finalized shard %s (%d clips -> %.2f MB)", shard_id, len(samples), out_path.stat().st_size / (1024 * 1024))
    return True


def _resolve_raw_emotion(row: dict[str, Any], features: Any) -> str | None:
    for col in ("style", "emotion", "label"):
        val = row.get(col)
        if val is None:
            continue
        if isinstance(val, (int, np.integer)) and features is not None and col in features:
            feat = features[col]
            if hasattr(feat, "int2str"):
                return str(feat.int2str(int(val)))
        return str(val)
    return None


def _run_a2f_sanity_probe(teacher: Audio2FaceV3Teacher) -> dict[str, Any]:
    """Run A2F-3D v3.0 once on a deterministic modulated speech-like signal and log diagnostics."""
    t = np.arange(SAMPLE_RATE * 2, dtype=np.float32) / float(SAMPLE_RATE)
    env = np.clip(np.sin(2.0 * np.pi * 2.5 * t) * 0.5 + 0.5, 0.0, 1.0) ** 2
    wav = (0.4 * env * (np.sin(2.0 * np.pi * 160 * t) + 0.5 * np.sin(2.0 * np.pi * 480 * t))).astype(np.float32)
    emo = map_emotion_label("happy")
    pred = teacher.infer_batch_waveforms([wav], emotions_6d=[emo])[0]
    bs = pred["blendshapes"]
    jaw_open = bs[:, 24]
    stats = {
        "backend": teacher.backend,
        "frames": int(bs.shape[0]),
        "bs_min": float(np.min(bs)),
        "bs_max": float(np.max(bs)),
        "bs_mean_std": float(np.mean(np.std(bs, axis=0))),
        "jaw_open_min": float(np.min(jaw_open)),
        "jaw_open_max": float(np.max(jaw_open)),
        "jaw_open_std": float(np.std(jaw_open)),
        "gaze_abs_max": float(np.max(np.abs(pred["gaze_offset"]))),
        "finite": bool(np.all(np.isfinite(bs)) and np.all(np.isfinite(pred["gaze_offset"]))),
    }
    logger.info("A2F-3D v3.0 sanity probe: %s", json.dumps(stats))
    if not stats["finite"]:
        raise RuntimeError(f"A2F-3D v3.0 sanity probe produced non-finite output: {stats}")
    return stats


def _process_ravdess_hf_wavs(
    corpus_cfg: dict[str, Any],
    *,
    teacher: Audio2FaceV3Teacher,
    hf_token: str | None,
    shards_dir: Path,
    manifest: ShardManifest,
    rejection_log: RejectionTracker,
    q_cfg: QualityFilterConfig,
    shard_sec_target: float,
    watchdog: CUBudgetWatchdog | None,
    max_total_shards: int | None,
    shards_written: int,
) -> tuple[int, bool]:
    import soundfile as sf
    from huggingface_hub import HfApi, hf_hub_download

    cname = corpus_cfg["name"]
    hf_ds = corpus_cfg["hf_dataset"]
    max_c_shards = int(corpus_cfg.get("max_shards", 8))
    api = HfApi(token=hf_token)
    info = api.repo_info(hf_ds, repo_type="dataset")
    import random
    wav_files = sorted(s.rfilename for s in (info.siblings or []) if s.rfilename.lower().endswith(".wav"))
    random.Random(42).shuffle(wav_files)

    bucket: list[tuple[str, np.ndarray, np.ndarray]] = []
    bucket_dur = 0.0
    shard_idx = 0

    def _next_pending_shard() -> int:
        nonlocal shard_idx
        while manifest.is_done(f"{cname}_{shard_idx:04d}"):
            shard_idx += 1
        return shard_idx

    done_count = sum(1 for k in manifest.done_shards() if k.startswith(f"{cname}_"))
    if done_count >= max_c_shards:
        return shards_written, False

    for idx, rf in enumerate(wav_files):
        if watchdog and watchdog.check_and_handle().should_stop:
            return shards_written, True
        if max_total_shards is not None and shards_written >= max_total_shards:
            return shards_written, False
        if done_count >= max_c_shards:
            break

        try:
            local_wav = hf_hub_download(hf_ds, rf, repo_type="dataset", token=hf_token)
            raw, sr = sf.read(local_wav, dtype="float32")
            wav = _load_audio_16k_mono(raw, sr)
        except Exception as exc:
            rejection_log.record_reject(f"download_err_{type(exc).__name__}")
            continue

        dur_s = wav.size / float(SAMPLE_RATE)
        if dur_s < q_cfg.min_clip_seconds or dur_s > q_cfg.max_clip_seconds:
            rejection_log.record_reject("duration_out_of_range")
            continue

        emo_vec = map_emotion_label(parse_ravdess_emotion(rf))
        bucket.append((f"{cname}_{idx:06d}", wav, emo_vec))
        bucket_dur += dur_s

        if bucket_dur >= shard_sec_target:
            sidx = _next_pending_shard()
            shard_id = f"{cname}_{sidx:04d}"
            manifest.register(shard_id, {"corpus": cname})
            manifest.mark_running(shard_id)
            try:
                preds = teacher.infer_batch_waveforms([b[1] for b in bucket], emotions_6d=[b[2] for b in bucket])
                samples: list[DyadicSample] = []
                for (sid, w, e), pred in zip(bucket, preds):
                    neck = np.zeros((pred["blendshapes"].shape[0], 3), dtype=np.float32)
                    ok, reason = check_clip_quality(w, pred["blendshapes"], neck, mode=0, cfg=q_cfg)
                    if not ok:
                        rejection_log.record_reject(reason)
                        continue
                    rejection_log.record_accept()
                    samples.append(_build_speaking_sample(sid, cname, w, e, pred))
                if _finalize_bucket(shard_id, samples, shards_dir, manifest, rejection_log, {"corpus": cname, "mode": 0}):
                    shards_written += 1
                    done_count += 1
            except Exception as exc:
                manifest.mark_failed(shard_id, str(exc))
                raise
            finally:
                bucket.clear()
                bucket_dur = 0.0
                shard_idx += 1

    return shards_written, False


def _process_hdtf_pose_speaking(
    corpus_cfg: dict[str, Any],
    *,
    teacher: Audio2FaceV3Teacher,
    pose_teacher: MediaPipePoseTeacher,
    ser: Apache2EmotionClassifier,
    hf_token: str | None,
    shards_dir: Path,
    manifest: ShardManifest,
    rejection_log: RejectionTracker,
    q_cfg: QualityFilterConfig,
    shard_sec_target: float,
    watchdog: CUBudgetWatchdog | None,
    max_total_shards: int | None,
    shards_written: int,
) -> tuple[int, bool]:
    from huggingface_hub import HfApi, hf_hub_download

    cname = corpus_cfg["name"]
    hf_ds = corpus_cfg["hf_dataset"]
    max_c_shards = int(corpus_cfg.get("max_shards", 8))
    max_clips = int(corpus_cfg.get("max_clips", 450))
    done_count = sum(1 for k in manifest.done_shards() if k.startswith(f"{cname}_"))
    if done_count >= max_c_shards:
        return shards_written, False

    api = HfApi(token=hf_token)
    info = api.repo_info(hf_ds, repo_type="dataset")
    mp4s = sorted(s.rfilename for s in (info.siblings or []) if s.rfilename.lower().endswith(".mp4"))
    # Subsample evenly across speakers for maximum diversity
    if len(mp4s) > max_clips:
        step = len(mp4s) / float(max_clips)
        mp4s = [mp4s[int(i * step)] for i in range(max_clips)]

    samples: list[DyadicSample] = []
    bucket_dur = 0.0
    shard_idx = 0

    for idx, rf in enumerate(mp4s):
        if watchdog and watchdog.check_and_handle().should_stop:
            return shards_written, True
        if max_total_shards is not None and shards_written >= max_total_shards:
            return shards_written, False
        if done_count >= max_c_shards:
            break

        try:
            mp4_path = Path(hf_hub_download(hf_ds, rf, repo_type="dataset", token=hf_token))
            wav = _extract_audio_from_video_ffmpeg(mp4_path)
            dur_s = wav.size / float(SAMPLE_RATE)
            if dur_s < q_cfg.min_clip_seconds or dur_s > q_cfg.max_clip_seconds:
                rejection_log.record_reject("hdtf_duration")
                continue
            mp_out = pose_teacher.extract_video(mp4_path)
            emo_vec = ser.predict(wav)
            pred = teacher.infer_batch_waveforms(
                [wav],
                emotions_6d=[emo_vec],
                target_frames_list=[mp_out["blendshapes"].shape[0]],
            )[0]
            # Hybrid teacher: A2F-3D v3.0 mouth/lip expression + real human MediaPipe head pose, gaze & blinks!
            ok, reason = check_clip_quality(wav, pred["blendshapes"], mp_out["neck_pose"], mode=0, cfg=q_cfg)
            if not ok:
                rejection_log.record_reject(f"hdtf_{reason}")
                continue
            rejection_log.record_accept()
            samples.append(
                _build_speaking_sample(
                    f"{cname}_{idx:06d}",
                    cname,
                    wav,
                    emo_vec,
                    pred,
                    neck_pose=mp_out["neck_pose"],
                    gaze_override=mp_out["gaze_offset"],
                    blink_override=mp_out["blink_micro"],
                )
            )
            bucket_dur += dur_s
        except Exception as exc:
            rejection_log.record_reject(f"hdtf_err_{type(exc).__name__}")
            logger.debug("HDTF clip %s skipped: %s", rf, exc)
            continue

        if bucket_dur >= shard_sec_target:
            while manifest.is_done(f"{cname}_{shard_idx:04d}"):
                shard_idx += 1
            shard_id = f"{cname}_{shard_idx:04d}"
            manifest.register(shard_id, {"corpus": cname, "mode": 0, "hybrid_pose": True})
            manifest.mark_running(shard_id)
            if _finalize_bucket(shard_id, samples, shards_dir, manifest, rejection_log, {"corpus": cname, "mode": 0}):
                shards_written += 1
                done_count += 1
            samples.clear()
            bucket_dur = 0.0
            shard_idx += 1

    if samples and done_count < max_c_shards:
        while manifest.is_done(f"{cname}_{shard_idx:04d}"):
            shard_idx += 1
        shard_id = f"{cname}_{shard_idx:04d}"
        manifest.register(shard_id, {"corpus": cname, "mode": 0, "hybrid_pose": True})
        manifest.mark_running(shard_id)
        if _finalize_bucket(shard_id, samples, shards_dir, manifest, rejection_log, {"corpus": cname, "mode": 0}):
            shards_written += 1

    return shards_written, False


def _process_seamless_dyadic_listening(
    corpus_cfg: dict[str, Any],
    *,
    pose_teacher: MediaPipePoseTeacher,
    ser: Apache2EmotionClassifier,
    hf_token: str | None,
    shards_dir: Path,
    manifest: ShardManifest,
    rejection_log: RejectionTracker,
    q_cfg: QualityFilterConfig,
    shard_sec_target: float,
    watchdog: CUBudgetWatchdog | None,
    max_total_shards: int | None,
    shards_written: int,
) -> tuple[int, bool]:
    """Extract REAL dyadic active-listening ($m=1$) samples from Meta Seamless Interaction tar archives.

    For each interaction pair (P0, P1), whenever participant A is speaking and participant B is mostly
    silent (per ground-truth VAD), pair A's audio with B's real listening video (MediaPipe head nods,
    curious brow lifts, warm micro-smiles, gaze, blinks, mouth kept smoothly closed).
    """
    import soundfile as sf
    from huggingface_hub import hf_hub_download

    cname = corpus_cfg["name"]
    hf_ds = corpus_cfg["hf_dataset"]
    archives = list(corpus_cfg.get("archives", []))
    max_pairs = int(corpus_cfg.get("max_pairs_per_archive", 180))
    max_c_shards = int(corpus_cfg.get("max_shards", 12))
    done_count = sum(1 for k in manifest.done_shards() if k.startswith(f"{cname}_"))
    if done_count >= max_c_shards:
        return shards_written, False

    schema_mouth_open = (24, 30, 31, 32, 33, 38, 39, 40, 41)  # approximate mouth open idx check
    samples: list[DyadicSample] = []
    bucket_dur = 0.0
    shard_idx = 0

    for arc_idx, archive_path in enumerate(archives):
        if watchdog and watchdog.check_and_handle().should_stop:
            return shards_written, True
        if done_count >= max_c_shards:
            break

        logger.info("Downloading Seamless archive %s...", archive_path)
        local_tar = Path(hf_hub_download(hf_ds, archive_path, repo_type="dataset", token=hf_token))

        # Group archive members by interaction key `V*_S*_I*_P*`
        entries: dict[str, dict[str, bytes]] = {}
        try:
            with tarfile.open(local_tar, "r") as tf:
                for member in tf:
                    if not member.isfile():
                        continue
                    stem, _, ext = member.name.rpartition(".")
                    ext = ext.lower()
                    if ext not in ("mp4", "wav", "json"):
                        continue
                    fobj = tf.extractfile(member)
                    if fobj is None:
                        continue
                    entries.setdefault(stem, {})[ext] = fobj.read()
        finally:
            # Free ~1 GB archive promptly on Colab disk after reading required pairs if needed
            pass

        # Pair participants sharing prefix before `_P`
        by_interaction: dict[str, list[tuple[str, dict[str, bytes]]]] = {}
        for stem, blobs in entries.items():
            if "_P" not in stem:
                continue
            if "mp4" not in blobs or "wav" not in blobs:
                continue
            prefix = stem.rsplit("_P", 1)[0]
            by_interaction.setdefault(prefix, []).append((stem, blobs))

        pairs_used = 0
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            for prefix, participants in sorted(by_interaction.items()):
                if watchdog and watchdog.check_and_handle().should_stop:
                    return shards_written, True
                if len(participants) < 2 or pairs_used >= max_pairs or done_count >= max_c_shards:
                    continue
                (stem_a, blobs_a), (stem_b, blobs_b) = participants[0], participants[1]
                for speaker_stem, speaker_b, listener_stem, listener_b in (
                    (stem_a, blobs_a, stem_b, blobs_b),
                    (stem_b, blobs_b, stem_a, blobs_a),
                ):
                    if pairs_used >= max_pairs or done_count >= max_c_shards:
                        break
                    try:
                        raw_sp, sr_sp = sf.read(io.BytesIO(speaker_b["wav"]), dtype="float32")
                        wav_sp = _load_audio_16k_mono(raw_sp, sr_sp)
                        dur_s = wav_sp.size / float(SAMPLE_RATE)
                        if dur_s < 2.0:
                            continue

                        mp4_listener = tmp_root / f"{Path(listener_stem).name}.mp4"
                        mp4_listener.write_bytes(listener_b["mp4"])
                        mp_lis = pose_teacher.extract_video(mp4_listener)
                        mp4_listener.unlink(missing_ok=True)

                        t_full = mp_lis["blendshapes"].shape[0]
                        if t_full < int(2.0 * TARGET_FPS):
                            continue

                        # Use ground-truth VAD when present in WebDataset JSON
                        vad_sp = None
                        vad_li = None
                        if "json" in speaker_b:
                            j_sp = json.loads(speaker_b["json"].decode("utf-8", errors="ignore"))
                            raw_vad = j_sp.get("metadata:vad") or j_sp.get("vad") or []
                            if isinstance(raw_vad, list) and raw_vad:
                                vad_sp = intervals_to_vad_mask(raw_vad, t_full, fps=TARGET_FPS)
                        if "json" in listener_b:
                            j_li = json.loads(listener_b["json"].decode("utf-8", errors="ignore"))
                            raw_vad = j_li.get("metadata:vad") or j_li.get("vad") or []
                            if isinstance(raw_vad, list) and raw_vad:
                                vad_li = intervals_to_vad_mask(raw_vad, t_full, fps=TARGET_FPS)

                        # Slide 8-second windows where speaker talks & listener is genuinely listening
                        win_f = 8 * TARGET_FPS
                        hop_f = 6 * TARGET_FPS
                        for s_f in range(0, max(1, t_full - win_f + 1), hop_f):
                            e_f = min(t_full, s_f + win_f)
                            if (e_f - s_f) < 2 * TARGET_FPS:
                                continue
                            s_wav = int(round((s_f / float(TARGET_FPS)) * SAMPLE_RATE))
                            e_wav = min(wav_sp.size, int(round((e_f / float(TARGET_FPS)) * SAMPLE_RATE)))
                            seg_wav = wav_sp[s_wav:e_wav]
                            seg_bs = mp_lis["blendshapes"][s_f:e_f].copy()
                            seg_neck = mp_lis["neck_pose"][s_f:e_f]
                            seg_gaze = mp_lis["gaze_offset"][s_f:e_f]
                            seg_blink = mp_lis["blink_micro"][s_f:e_f]
                            seg_vad_sp = vad_sp[s_f:e_f] if vad_sp is not None else None
                            seg_vad_li = vad_li[s_f:e_f] if vad_li is not None else None

                            # Ensure speaker is talking (>25%) & listener isn't talking over them (<12%)
                            if seg_vad_sp is not None and float(np.mean(seg_vad_sp)) < 0.25:
                                continue
                            if seg_vad_li is not None and float(np.mean(seg_vad_li)) > 0.12:
                                continue
                            # Also guard against listener jawOpen talking overlap when VAD JSON is missing
                            if float(np.mean(seg_bs[:, 24])) > 0.18:
                                continue

                            # Clamp listener mouth-open gently toward neutral listening silence
                            ok, reason = check_clip_quality(seg_wav, seg_bs, seg_neck, mode=1, cfg=q_cfg)
                            if not ok:
                                rejection_log.record_reject(f"seamless_{reason}")
                                continue

                            emo_vec = ser.predict(seg_wav)
                            vad_lbl, eot_lbl, bc_lbl = compute_companion_labels_from_audio(
                                seg_wav,
                                seg_bs.shape[0],
                                sample_rate=SAMPLE_RATE,
                                fps=TARGET_FPS,
                                vad_override=seg_vad_sp,
                                listener_nod_signal=seg_neck[:, 1],
                            )
                            rejection_log.record_accept()
                            samples.append(
                                DyadicSample(
                                    sample_id=f"{cname}_{arc_idx}_{pairs_used:05d}_{s_f}",
                                    corpus=cname,
                                    audio_16k=seg_wav,
                                    blendshapes=seg_bs,
                                    neck_pose=seg_neck,
                                    gaze_offset=seg_gaze,
                                    blink_micro=seg_blink,
                                    emotion=emo_vec.astype(np.float32),
                                    mode=1,
                                    valid_mask=np.ones(seg_bs.shape[0], dtype=np.float32),
                                    vad_label=vad_lbl,
                                    eot_label=eot_lbl,
                                    backchannel_label=bc_lbl,
                                )
                            )
                            bucket_dur += seg_wav.size / float(SAMPLE_RATE)
                            pairs_used += 1

                            if bucket_dur >= shard_sec_target:
                                while manifest.is_done(f"{cname}_{shard_idx:04d}"):
                                    shard_idx += 1
                                shard_id = f"{cname}_{shard_idx:04d}"
                                manifest.register(shard_id, {"corpus": cname, "mode": 1})
                                manifest.mark_running(shard_id)
                                if _finalize_bucket(shard_id, samples, shards_dir, manifest, rejection_log, {"corpus": cname, "mode": 1}):
                                    shards_written += 1
                                    done_count += 1
                                samples.clear()
                                bucket_dur = 0.0
                                shard_idx += 1
                                if done_count >= max_c_shards or (max_total_shards is not None and shards_written >= max_total_shards):
                                    break
                    except Exception as exc:
                        rejection_log.record_reject(f"seamless_err_{type(exc).__name__}")
                        logger.debug("Seamless pair %s skipped: %s", prefix, exc)
                        continue

        # Flush remaining samples from this archive
        if samples and done_count < max_c_shards:
            while manifest.is_done(f"{cname}_{shard_idx:04d}"):
                shard_idx += 1
            shard_id = f"{cname}_{shard_idx:04d}"
            manifest.register(shard_id, {"corpus": cname, "mode": 1})
            manifest.mark_running(shard_id)
            if _finalize_bucket(shard_id, samples, shards_dir, manifest, rejection_log, {"corpus": cname, "mode": 1}):
                shards_written += 1
                done_count += 1
            samples.clear()
            bucket_dur = 0.0
            shard_idx += 1

        # Remove downloaded tar cache so Colab disk stays lean
        try:
            real_tar = local_tar.resolve()
            local_tar.unlink(missing_ok=True)
            if real_tar != local_tar:
                real_tar.unlink(missing_ok=True)
        except Exception:
            pass

    return shards_written, False


def run_data_factory(
    config_path: Path | str,
    persistence_root: Path | str,
    *,
    dataset_hf_sync: HFHubSync | None = None,
    watchdog: CUBudgetWatchdog | None = None,
    webhook_url: str | None = None,
    max_shards: int | None = None,
    smoke_mode: bool = False,
    hf_token: str | None = None,
    skip_video_tracks: bool = False,
) -> dict[str, Any]:
    """Build verified Parquet shards with idempotent shard-level resume."""
    cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    assert_license_permitted(cfg["teacher_arkit"]["model_name"], context="phase1 teacher_arkit")
    assert_license_permitted(cfg["emotion_classifier"]["model_id"], context="phase1 emotion_classifier")
    if cfg["teacher_arkit"].get("allow_audio2emotion"):
        assert_license_permitted("audio2emotion", context="phase1 config")

    shards_dir = Path(persistence_root) / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    manifest = ShardManifest(shards_dir / "manifest.json", hf_sync=dataset_hf_sync)
    rejection_log = RejectionTracker()

    if smoke_mode:
        shard_id = "smoke_000"
        manifest.register(shard_id, {"corpus": "synthetic_smoke"})
        if manifest.is_done(shard_id):
            logger.info("Smoke shard %s already done; skipping.", shard_id)
            return {"status": "resumed_done", "shard_id": shard_id, "manifest": str(manifest.path)}
        manifest.mark_running(shard_id)
        samples = generate_smoke_samples(num_speaking=2, num_listening=2, duration_s=10.0, seed=42)
        q_cfg = QualityFilterConfig()
        kept: list[DyadicSample] = []
        for s in samples:
            ok, reason = check_clip_quality(s.audio_16k, s.blendshapes, s.neck_pose, mode=s.mode, cfg=q_cfg)
            if ok:
                rejection_log.record_accept()
                kept.append(s)
            else:
                rejection_log.record_reject(reason)
        shard_path = shards_dir / f"{shard_id}.parquet"
        write_parquet_shard(kept, shard_path)
        digest = manifest.finalize_shard(
            shard_id,
            shard_path,
            f"shards/{shard_id}.parquet",
            stats={"num_clips": len(kept), "quality": rejection_log.summary()},
        )
        return {
            "status": "ok",
            "shard_id": shard_id,
            "shard_path": str(shard_path),
            "sha256": digest,
            "quality": rejection_log.summary(),
        }

    # Full Colab GPU Phase 1 path
    token = hf_token or os.environ.get("HF_TOKEN")
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    teacher = Audio2FaceV3Teacher(
        model_name=cfg["teacher_arkit"]["model_name"],
        allow_audio2emotion=bool(cfg["teacher_arkit"].get("allow_audio2emotion", False)),
        target_fps=int(cfg.get("fps", 60)),
        batch_size=int(cfg["teacher_arkit"].get("batch_size", 16)),
        hf_token=token,
        cache_dir=str(Path(persistence_root) / "hf_cache"),
        device=device,
    )
    if not teacher.available:
        raise RuntimeError("Audio2Face-3D v3.0 backend unavailable.")

    probe_stats = _run_a2f_sanity_probe(teacher)
    ser = Apache2EmotionClassifier(cfg["emotion_classifier"]["model_id"], device=device)
    q_cfg = QualityFilterConfig(**{
        k: v for k, v in cfg.get("quality_filters", {}).items() if hasattr(QualityFilterConfig, k)
    })
    shard_sec_target = float(cfg.get("shard_duration_seconds", 240.0))
    shards_written = 0

    from datasets import load_dataset  # type: ignore[import-not-found]

    # Track 1: Speaking audio corpora -> Audio2Face-3D v3.0
    for corpus_cfg in cfg["corpora"].get("speaking", []):
        if max_shards is not None and shards_written >= max_shards:
            break
        cname = corpus_cfg["name"]
        source = corpus_cfg.get("source", "hf_datasets")

        if source == "hf_wav_files":
            shards_written, stopped = _process_ravdess_hf_wavs(
                corpus_cfg,
                teacher=teacher,
                hf_token=token,
                shards_dir=shards_dir,
                manifest=manifest,
                rejection_log=rejection_log,
                q_cfg=q_cfg,
                shard_sec_target=shard_sec_target,
                watchdog=watchdog,
                max_total_shards=max_shards,
                shards_written=shards_written,
            )
            if stopped:
                send_webhook(webhook_url, f"Phase 1 paused cleanly by CU watchdog during {cname}.")
                return {"status": "watchdog_stopped", "shards_written": shards_written, "probe": probe_stats, "quality": rejection_log.summary()}
            continue

        hf_ds = corpus_cfg.get("hf_dataset")
        if not hf_ds:
            continue

        max_c_shards = int(corpus_cfg.get("max_shards", 12))
        done_count = sum(1 for k in manifest.done_shards() if k.startswith(f"{cname}_"))
        if done_count >= max_c_shards:
            logger.info("Corpus %s already hit max_shards=%d (%d done); skipping.", cname, max_c_shards, done_count)
            continue

        logger.info("Loading speaking corpus %s (%s)...", cname, hf_ds)
        use_streaming = bool(corpus_cfg.get("streaming", True))
        ds = load_dataset(
            hf_ds,
            corpus_cfg.get("config"),
            split=corpus_cfg.get("split", "train"),
            streaming=use_streaming,
            token=token,
        )
        shuffle_seed = corpus_cfg.get("shuffle_seed")
        if shuffle_seed is not None:
            if use_streaming:
                ds = ds.shuffle(seed=int(shuffle_seed), buffer_size=int(corpus_cfg.get("shuffle_buffer", 2000)))
            else:
                ds = ds.shuffle(seed=int(shuffle_seed))
        features = getattr(ds, "features", None)
        bucket: list[tuple[str, np.ndarray, np.ndarray]] = []
        bucket_dur = 0.0
        shard_idx = 0

        for row_idx, row in enumerate(ds):
            if watchdog and watchdog.check_and_handle().should_stop:
                send_webhook(webhook_url, f"Phase 1 paused cleanly by CU watchdog during {cname} shard {shard_idx}.")
                return {"status": "watchdog_stopped", "shards_written": shards_written, "probe": probe_stats, "quality": rejection_log.summary()}
            if (max_shards is not None and shards_written >= max_shards) or done_count >= max_c_shards:
                break

            audio_16k = _decode_hf_audio_field(row.get("audio"))
            dur_s = audio_16k.size / float(SAMPLE_RATE)
            if dur_s < q_cfg.min_clip_seconds or dur_s > q_cfg.max_clip_seconds:
                rejection_log.record_reject("duration_out_of_range")
                continue

            raw_emo = _resolve_raw_emotion(row, features)
            emo_vec = map_emotion_label(raw_emo) if raw_emo is not None else ser.predict(audio_16k)
            bucket.append((f"{cname}_{row_idx:06d}", audio_16k, emo_vec))
            bucket_dur += dur_s

            if bucket_dur >= shard_sec_target:
                while manifest.is_done(f"{cname}_{shard_idx:04d}"):
                    shard_idx += 1
                shard_id = f"{cname}_{shard_idx:04d}"
                manifest.register(shard_id, {"corpus": cname, "mode": 0})
                manifest.mark_running(shard_id)
                try:
                    preds = teacher.infer_batch_waveforms(
                        [b[1] for b in bucket],
                        emotions_6d=[b[2] for b in bucket],
                    )
                    shard_samples: list[DyadicSample] = []
                    for (sid, wav, emo), pred in zip(bucket, preds):
                        neck = np.zeros((pred["blendshapes"].shape[0], 3), dtype=np.float32)
                        ok, reason = check_clip_quality(wav, pred["blendshapes"], neck, mode=0, cfg=q_cfg)
                        if not ok:
                            rejection_log.record_reject(reason)
                            continue
                        rejection_log.record_accept()
                        shard_samples.append(_build_speaking_sample(sid, cname, wav, emo, pred))
                    if _finalize_bucket(shard_id, shard_samples, shards_dir, manifest, rejection_log, {"corpus": cname, "mode": 0}):
                        shards_written += 1
                        done_count += 1
                except Exception as exc:
                    manifest.mark_failed(shard_id, str(exc))
                    raise
                finally:
                    bucket.clear()
                    bucket_dur = 0.0
                    shard_idx += 1

    # Track 2 & 3: Real MediaPipe Face Landmarker video tracks (HDTF speaking pose + Seamless listening m=1)
    if not skip_video_tracks:
        mp_asset = _ensure_mediapipe_asset(
            Path(persistence_root) / cfg["teacher_pose_listening"].get("model_asset", "face_landmarker.task")
        )
        pose_teacher = MediaPipePoseTeacher(
            mp_asset,
            target_fps=int(cfg.get("fps", 60)),
            savgol_window=int(cfg["teacher_pose_listening"].get("savgol_window", 5)),
            savgol_polyorder=int(cfg["teacher_pose_listening"].get("savgol_polyorder", 2)),
        )

        for corpus_cfg in cfg["corpora"].get("speaking_video_pose", []):
            if max_shards is not None and shards_written >= max_shards:
                break
            shards_written, stopped = _process_hdtf_pose_speaking(
                corpus_cfg,
                teacher=teacher,
                pose_teacher=pose_teacher,
                ser=ser,
                hf_token=token,
                shards_dir=shards_dir,
                manifest=manifest,
                rejection_log=rejection_log,
                q_cfg=q_cfg,
                shard_sec_target=shard_sec_target,
                watchdog=watchdog,
                max_total_shards=max_shards,
                shards_written=shards_written,
            )
            if stopped:
                send_webhook(webhook_url, "Phase 1 paused cleanly by CU watchdog during HDTF pose track.")
                return {"status": "watchdog_stopped", "shards_written": shards_written, "probe": probe_stats, "quality": rejection_log.summary()}

        for corpus_cfg in cfg["corpora"].get("listening", []):
            if max_shards is not None and shards_written >= max_shards:
                break
            if corpus_cfg.get("source") != "hf_webdataset_tar":
                continue
            shards_written, stopped = _process_seamless_dyadic_listening(
                corpus_cfg,
                pose_teacher=pose_teacher,
                ser=ser,
                hf_token=token,
                shards_dir=shards_dir,
                manifest=manifest,
                rejection_log=rejection_log,
                q_cfg=q_cfg,
                shard_sec_target=shard_sec_target,
                watchdog=watchdog,
                max_total_shards=max_shards,
                shards_written=shards_written,
            )
            if stopped:
                send_webhook(webhook_url, "Phase 1 paused cleanly by CU watchdog during Seamless listening track.")
                return {"status": "watchdog_stopped", "shards_written": shards_written, "probe": probe_stats, "quality": rejection_log.summary()}

    send_webhook(webhook_url, f"Phase 1 complete: {shards_written} shards verified (total done={len(manifest.done_shards())}).")
    return {
        "status": "ok",
        "shards_written": shards_written,
        "total_done_shards": len(manifest.done_shards()),
        "probe": probe_stats,
        "quality": rejection_log.summary(),
    }
