"""Detached unattended Modal GPU runner for ParaMe Unified Dyadic Brain (Phase 2 + Phase 3).

Runs entirely in the cloud so training continues after turning off your local machine.
Checkpoints, verified FP32/FP16/INT8 ONNX models, ablations, and logs persist to the
`parame-weights` Modal Volume under `/vol/dyadic_brain/`. If `HF_TOKEN` is present in
`parame-secrets`, verified artifacts are also pushed to `harshalsap/parame`.

Launch (survives laptop shutdown):
    modal run --detach ml/modal_train.py

Download finished artifacts later:
    modal volume get parame-weights dyadic_brain/export ./ml/artifacts/modal_export
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "parame-dyadic-train"
VOLUME_NAME = "parame-weights"
PERSIST_ROOT = Path("/vol/dyadic_brain")
HF_DATASET_REPO = "harshalsap/parame"
HF_MODEL_REPO = "harshalsap/parame"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
parame_hf = modal.Secret.from_name("parame-hf")

train_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "libsndfile1")
    .pip_install(
        "torch>=2.3",
        "numpy>=1.24",
        "scipy>=1.10",
        "pyyaml>=6.0",
        "pyarrow>=14.0",
        "soundfile>=0.12",
        "huggingface_hub>=0.23",
        "onnx>=1.15",
        "onnxruntime>=1.17",
        "onnxscript>=0.1",
        "matplotlib>=3.7",
    )
    .add_local_dir(
        "ml",
        remote_path="/root/ml",
        copy=True,
        ignore=[
            ".venv",
            ".venv/**",
            "artifacts",
            "artifacts/**",
            "__pycache__",
            "**/__pycache__",
            ".pytest_cache",
            ".pytest_cache/**",
            "notebooks",
            "notebooks/**",
            "tests",
            "tests/**",
            "*.pyc",
            "*.pt",
            "*.onnx",
            "*.parquet",
        ],
    )
)


class _VolumeCommitter:
    """Commits Modal Volume periodically so checkpoints survive any interruption."""

    def __init__(self, volume: modal.Volume, interval_s: float = 180.0) -> None:
        self._volume = volume
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="modal-vol-commit", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=15.0)
        self.commit_now()

    def commit_now(self) -> None:
        try:
            self._volume.commit()
        except Exception as exc:
            logging.warning("Modal volume commit warning: %s", type(exc).__name__)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval_s):
            self.commit_now()


def _download_public_shards(shards_dir: Path, expected_min: int = 83) -> list[Path]:
    from huggingface_hub import snapshot_download

    shards_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(shards_dir.glob("*.parquet"))
    if len(existing) >= expected_min:
        logging.info("Found %d cached Parquet shards on volume; skipping download.", len(existing))
        return existing

    logging.info("Downloading verified Parquet shards from public dataset %s...", HF_DATASET_REPO)
    snapshot_download(
        repo_id=HF_DATASET_REPO,
        repo_type="dataset",
        allow_patterns=["shards/*.parquet", "manifest.json"],
        local_dir=str(shards_dir.parent),
        token=os.environ.get("HF_TOKEN") or None,
    )
    found = sorted(shards_dir.glob("*.parquet"))
    if not found:
        raise RuntimeError(f"No Parquet shards found under {shards_dir} after download.")
    logging.info("Downloaded %d Parquet shards (%.1f MB).", len(found), sum(p.stat().st_size for p in found) / 1e6)
    return found


@app.function(
    image=train_image,
    gpu=["L4", "A10G"],
    cpu=4.0,
    memory=16384,
    timeout=14400,  # 4h hard wall-clock safety cap (~$3.20-$4.40 max)
    retries=0,
    volumes={"/vol": vol},
    secrets=[parame_hf],
)
def run_dyadic_training(
    *,
    student_max_steps: int = 60000,
    companion_max_steps: int = 25000,
    run_ablations: bool = True,
    ablation_eval_steps: int = 2000,
) -> dict[str, Any]:
    os.chdir("/root")
    PERSIST_ROOT.mkdir(parents=True, exist_ok=True)
    log_dir = PERSIST_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "modal_train.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")],
        force=True,
    )
    logger = logging.getLogger("parame.modal_train")

    import torch

    from ml.colab.sync import HFHubSync
    from ml.eval.ablations import run_ablation_suite
    from ml.export.export_onnx import (
        export_companion_suite,
        export_dyadic_student_suite,
        load_companion_from_checkpoint,
        load_student_from_checkpoint,
    )
    from ml.export.verify_onnx import publish_model_artifacts, verify_companion_onnx, verify_dyadic_onnx
    from ml.training.train_companion import train_companion
    from ml.training.trainer import train_student

    hf_token = (os.environ.get("HF_TOKEN") or "").strip() or None
    model_repo = (os.environ.get("HF_MODEL_REPO") or HF_MODEL_REPO).strip()
    model_sync = HFHubSync(model_repo, hf_token, repo_type="model", private=False) if hf_token else None

    logger.info(
        "Starting ParaMe Dyadic Brain training | cuda=%s device=%s has_hf_token=%s student_steps=%d companion_steps=%d ablations=%s",
        torch.cuda.is_available(),
        torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        bool(hf_token),
        student_max_steps,
        companion_max_steps,
        run_ablations,
    )

    t0 = time.monotonic()
    committer = _VolumeCommitter(vol, interval_s=180.0)
    committer.start()
    summary: dict[str, Any] = {
        "status": "running",
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        "has_hf_token": bool(hf_token),
        "persist_root": str(PERSIST_ROOT),
    }

    try:
        # 1. Fetch verified Phase 1 Parquet shards (83/95) onto persistent Modal volume.
        shards_dir = PERSIST_ROOT / "shards"
        shard_paths = _download_public_shards(shards_dir, expected_min=83)
        committer.commit_now()
        summary["num_shards"] = len(shard_paths)

        # 2. Phase 2: DyadicAvatarBrain (5.05M causal streaming student, native bf16 on L4).
        logger.info("=== PHASE 2: DyadicAvatarBrain Student (%d steps) ===", student_max_steps)
        s_res = train_student(
            "ml/configs/phase2_student.yaml",
            shard_paths,
            PERSIST_ROOT,
            model_hf_sync=model_sync,
            run_name="dyadic_student_v1",
            max_steps_override=student_max_steps,
        )
        committer.commit_now()

        student = load_student_from_checkpoint(s_res["best_checkpoint_path"])
        s_exp_dir = PERSIST_ROOT / "export" / "student"
        s_exp = export_dyadic_student_suite(student, s_exp_dir)
        s_reports = {
            prec: verify_dyadic_onnx(path, s_exp["hidden_shape"], check_size_gate=(prec == "int8"))
            for prec, path in s_exp["artifacts"].items()
        }
        publish_model_artifacts(
            s_exp_dir,
            s_reports,
            model_sync,
            remote_subdir="onnx/student",
            write_readme=True,
            readme_title="ParaMe Unified Dyadic Browser Avatar Brain",
        )
        summary["student"] = {
            "status": s_res.get("status"),
            "global_step": s_res.get("global_step"),
            "epoch": s_res.get("epoch"),
            "num_params": s_res.get("num_params"),
            "best_val_loss": s_res.get("best_loss"),
            "final_val": s_res.get("final_val"),
            "onnx_reports": s_reports,
        }
        logger.info("Student ONNX verification: %s", json.dumps({k: v.get("passed") for k, v in s_reports.items()}))
        committer.commit_now()

        # 3. Phase 3: TinyUserEmotionEoT (240K companion, VAD + EoT + backchannel + 6-D emotion).
        logger.info("=== PHASE 3: TinyUserEmotionEoT Companion (%d steps) ===", companion_max_steps)
        c_res = train_companion(
            "ml/configs/phase3_companion.yaml",
            shard_paths,
            PERSIST_ROOT,
            model_hf_sync=model_sync,
            max_steps_override=companion_max_steps,
        )
        committer.commit_now()

        companion = load_companion_from_checkpoint(c_res["checkpoint_path"])
        c_exp_dir = PERSIST_ROOT / "export" / "companion"
        c_exp = export_companion_suite(companion, c_exp_dir)
        c_reports = {
            prec: verify_companion_onnx(path, c_exp["hidden_shape"], max_size_mb=3.0 if prec == "int8" else 10.0)
            for prec, path in c_exp["artifacts"].items()
        }
        publish_model_artifacts(
            c_exp_dir,
            c_reports,
            model_sync,
            remote_subdir="onnx/companion",
            write_readme=False,
        )
        summary["companion"] = {
            "status": c_res.get("status"),
            "global_step": c_res.get("global_step"),
            "num_params": c_res.get("num_params"),
            "best_val_loss": c_res.get("best_loss"),
            "final_val": c_res.get("final_val"),
            "onnx_reports": c_reports,
        }
        logger.info("Companion ONNX verification: %s", json.dumps({k: v.get("passed") for k, v in c_reports.items()}))
        committer.commit_now()

        # 4. Controlled val-split ablations (optional, compact 2K steps per variant by default).
        if run_ablations:
            logger.info("=== PHASE 3b: Ablation Suite (%d steps/variant) ===", ablation_eval_steps)
            ab_rows = run_ablation_suite(
                "ml/configs/phase2_student.yaml",
                "ml/configs/phase3_companion.yaml",
                shard_paths,
                PERSIST_ROOT,
                experiments_md=PERSIST_ROOT / "EXPERIMENTS.md",
                eval_steps_override=ablation_eval_steps,
                model_hf_sync=model_sync,
            )
            summary["ablations"] = ab_rows

        summary["status"] = "completed"
        summary["elapsed_s"] = round(time.monotonic() - t0, 1)
        (PERSIST_ROOT / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        if model_sync and model_sync.enabled:
            model_sync.upload_file(log_file, "logs/modal_train.log", "publish modal training log")
            model_sync.upload_file(PERSIST_ROOT / "run_summary.json", "logs/modal_run_summary.json", "publish modal run summary")
        logger.info("=== TRAINING COMPLETE in %.1fs ===", summary["elapsed_s"])
        return summary
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["elapsed_s"] = round(time.monotonic() - t0, 1)
        (PERSIST_ROOT / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        logger.exception("Training failed")
        raise
    finally:
        committer.stop()


@app.function(
    image=train_image,
    gpu=["L4", "A10G"],
    cpu=4.0,
    memory=16384,
    timeout=2400,  # 40 min hard cap (~$0.10-$0.20 expected)
    retries=0,
    volumes={"/vol": vol},
    secrets=[parame_hf],
)
def finish_best_and_companion(*, companion_max_steps: int = 8000) -> dict[str, Any]:
    """Export the saved best student checkpoint (`step=9000`) and train + export the tiny companion."""
    os.chdir("/root")
    PERSIST_ROOT.mkdir(parents=True, exist_ok=True)
    log_dir = PERSIST_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "modal_export_companion.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")],
        force=True,
    )
    logger = logging.getLogger("parame.modal_finish")

    import torch

    from ml.colab.sync import HFHubSync
    from ml.export.export_onnx import (
        export_companion_suite,
        export_dyadic_student_suite,
        load_companion_from_checkpoint,
        load_student_from_checkpoint,
    )
    from ml.export.verify_onnx import publish_model_artifacts, verify_companion_onnx, verify_dyadic_onnx
    from ml.training.train_companion import train_companion

    hf_token = (os.environ.get("HF_TOKEN") or "").strip() or None
    model_repo = (os.environ.get("HF_MODEL_REPO") or HF_MODEL_REPO).strip()
    model_sync = HFHubSync(model_repo, hf_token, repo_type="model", private=False) if hf_token else None

    t0 = time.monotonic()
    committer = _VolumeCommitter(vol, interval_s=120.0)
    committer.start()
    summary: dict[str, Any] = {
        "status": "running",
        "mode": "finish_best",
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        "has_hf_token": bool(hf_token),
        "persist_root": str(PERSIST_ROOT),
    }

    try:
        shards_dir = PERSIST_ROOT / "shards"
        shard_paths = _download_public_shards(shards_dir, expected_min=83)
        summary["num_shards"] = len(shard_paths)

        # 1. Export & verify best student checkpoint if not already exported on the persistent volume.
        best_student_ckpt = PERSIST_ROOT / "checkpoints" / "dyadic_student_v1" / "checkpoint_best.pt"
        if not best_student_ckpt.exists():
            raise FileNotFoundError(f"Missing best student checkpoint: {best_student_ckpt}")
        raw_ckpt = torch.load(best_student_ckpt, map_location="cpu", weights_only=False)
        s_exp_dir = PERSIST_ROOT / "export" / "student"
        if (s_exp_dir / "dyadic_brain_int8.onnx").exists() and (s_exp_dir / "verification_report.json").exists():
            logger.info("Student ONNX suite already exported and verified on volume; skipping re-export.")
            s_reports = json.loads((s_exp_dir / "verification_report.json").read_text(encoding="utf-8"))
            summary["student"] = {
                "source_checkpoint": str(best_student_ckpt),
                "global_step": raw_ckpt.get("global_step"),
                "best_val_loss": raw_ckpt.get("best_val_metric"),
                "cached": True,
                "onnx_reports": s_reports,
            }
        else:
            logger.info(
                "Loaded student checkpoint_best.pt | global_step=%s best_val_metric=%s",
                raw_ckpt.get("global_step"),
                raw_ckpt.get("best_val_metric"),
            )
            student = load_student_from_checkpoint(best_student_ckpt)
            s_exp = export_dyadic_student_suite(student, s_exp_dir)
            s_reports = {
                prec: verify_dyadic_onnx(path, s_exp["hidden_shape"], check_size_gate=(prec == "int8"))
                for prec, path in s_exp["artifacts"].items()
            }
            publish_model_artifacts(
                s_exp_dir,
                s_reports,
                model_sync,
                remote_subdir="onnx/student",
                write_readme=True,
                readme_title="ParaMe Unified Dyadic Browser Avatar Brain",
            )
            summary["student"] = {
                "source_checkpoint": str(best_student_ckpt),
                "global_step": raw_ckpt.get("global_step"),
                "best_val_loss": raw_ckpt.get("best_val_metric"),
                "num_params": student.count_parameters(),
                "onnx_reports": s_reports,
            }
            logger.info("Student ONNX reports: %s", json.dumps({k: {"passed": v.get("passed"), "size_mb": v.get("size_mb"), "latency_ms": v.get("latency_ms_per_frame")} for k, v in s_reports.items()}))
            committer.commit_now()

        # 2. Train & export lightweight TinyUserEmotionEoT companion (240K params).
        logger.info("=== PHASE 3: TinyUserEmotionEoT Companion (%d steps) ===", companion_max_steps)
        c_res = train_companion(
            "ml/configs/phase3_companion.yaml",
            shard_paths,
            PERSIST_ROOT,
            model_hf_sync=model_sync,
            max_steps_override=companion_max_steps,
        )
        committer.commit_now()

        companion = load_companion_from_checkpoint(c_res["checkpoint_path"])
        c_exp_dir = PERSIST_ROOT / "export" / "companion"
        c_exp = export_companion_suite(companion, c_exp_dir)
        c_reports = {
            prec: verify_companion_onnx(path, c_exp["hidden_shape"], max_size_mb=3.0 if prec == "int8" else 10.0)
            for prec, path in c_exp["artifacts"].items()
        }
        publish_model_artifacts(
            c_exp_dir,
            c_reports,
            model_sync,
            remote_subdir="onnx/companion",
            write_readme=False,
        )
        summary["companion"] = {
            "status": c_res.get("status"),
            "global_step": c_res.get("global_step"),
            "num_params": c_res.get("num_params"),
            "best_val_loss": c_res.get("best_loss"),
            "final_val": c_res.get("final_val"),
            "onnx_reports": c_reports,
        }
        logger.info("Companion ONNX reports: %s", json.dumps({k: {"passed": v.get("passed"), "size_mb": v.get("size_mb"), "latency_ms": v.get("latency_ms_per_frame")} for k, v in c_reports.items()}))

        summary["status"] = "completed"
        summary["elapsed_s"] = round(time.monotonic() - t0, 1)
        summary_path = PERSIST_ROOT / "run_summary.json"
        summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        if model_sync and model_sync.enabled:
            model_sync.upload_file(log_file, "logs/modal_export_companion.log", "publish modal export+companion log")
            model_sync.upload_file(summary_path, "logs/modal_run_summary.json", "publish modal run summary")
        logger.info("=== FINISH_BEST COMPLETE in %.1fs ===", summary["elapsed_s"])
        return summary
    except Exception as exc:
        summary["status"] = "failed"
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["elapsed_s"] = round(time.monotonic() - t0, 1)
        (PERSIST_ROOT / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        logger.exception("finish_best_and_companion failed")
        raise
    finally:
        committer.stop()


@app.local_entrypoint()
def main(
    mode: str = "finish_best",
    student_steps: int = 60000,
    companion_steps: int = 8000,
    skip_ablations: bool = False,
    ablation_steps: int = 2000,
) -> None:
    if mode == "finish_best":
        res = finish_best_and_companion.remote(companion_max_steps=companion_steps)
    else:
        res = run_dyadic_training.remote(
            student_max_steps=student_steps,
            companion_max_steps=companion_steps,
            run_ablations=not skip_ablations,
            ablation_eval_steps=ablation_steps,
        )
    print(json.dumps(res, indent=2))
