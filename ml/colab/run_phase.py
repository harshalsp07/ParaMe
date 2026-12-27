"""Unified CLI runner for Colab unattended execution, SSH orchestration, and Zero-CU smoke tests."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

from ml.colab.sync import ShardManifest, build_sync_clients, mount_drive_or_local, send_webhook
from ml.colab.watchdog import CUBudgetWatchdog
from ml.data_factory.pipeline import run_data_factory
from ml.eval.ablations import run_ablation_suite
from ml.export.export_onnx import (
    export_companion_suite,
    export_dyadic_student_suite,
    load_companion_from_checkpoint,
    load_student_from_checkpoint,
)
from ml.export.verify_onnx import publish_model_artifacts, verify_companion_onnx, verify_dyadic_onnx
from ml.models.frontend import export_mel_parity_fixture
from ml.training.train_companion import train_companion
from ml.training.trainer import train_student

logger = logging.getLogger("parame.runner")


def run_smoke_test(persistence_root: Path | str, *, upload_to_hf: bool = False) -> dict[str, Any]:
    """Zero-CU end-to-end gate: shard -> 10 train steps -> ONNX FP32/FP16/INT8 -> parity & latency."""
    root = Path(persistence_root) / "smoke"
    root.mkdir(parents=True, exist_ok=True)
    ds_sync, model_sync, secrets = build_sync_clients(root)
    if not upload_to_hf:
        ds_sync = None
        model_sync = None
    watchdog = CUBudgetWatchdog("smoke")
    logger.info("Smoke secrets presence: %s | GPU: %s | upload_hf=%s", secrets.safe_summary(), watchdog.gpu_name, upload_to_hf)

    data_res = run_data_factory(
        "ml/configs/phase1_data.yaml",
        root,
        dataset_hf_sync=ds_sync,
        watchdog=watchdog,
        smoke_mode=True,
    )
    shard_path = Path(data_res.get("shard_path") or (root / "shards" / "smoke_000.parquet"))

    train_res = train_student(
        "ml/configs/phase2_student.yaml",
        [shard_path],
        root,
        model_hf_sync=model_sync,
        watchdog=watchdog,
        run_name="smoke_student",
        max_steps_override=10,
    )

    student = load_student_from_checkpoint(train_res["best_checkpoint_path"])
    export_dir = root / "export" / "student"
    export_res = export_dyadic_student_suite(student, export_dir)

    verify_reports: dict[str, Any] = {}
    for prec, onnx_path in export_res["artifacts"].items():
        verify_reports[f"student_{prec}"] = verify_dyadic_onnx(
            onnx_path,
            export_res["hidden_shape"],
            max_size_mb=10.0,
            max_stream_batch_diff=1e-3,
            max_latency_ms_per_frame=3.0,
            check_size_gate=(prec == "int8"),
        )

    comp_train = train_companion(
        "ml/configs/phase3_companion.yaml",
        [shard_path],
        root,
        model_hf_sync=model_sync,
        watchdog=watchdog,
        max_steps_override=5,
    )
    companion = load_companion_from_checkpoint(comp_train["checkpoint_path"])
    comp_export = export_companion_suite(companion, root / "export" / "companion")
    for prec, onnx_path in comp_export["artifacts"].items():
        verify_reports[f"companion_{prec}"] = verify_companion_onnx(
            onnx_path,
            comp_export["hidden_shape"],
            max_size_mb=3.0 if prec == "int8" else 10.0,
        )

    fixture_path = Path("frontend/__tests__/fixtures/dyadic_mel_parity.json")
    export_mel_parity_fixture(fixture_path)

    publish_model_artifacts(export_dir, verify_reports, model_sync, remote_subdir="smoke/student", write_readme=False)
    all_passed = all(r.get("passed", False) for r in verify_reports.values())
    summary = {
        "phase": "smoke",
        "passed": all_passed,
        "student_params": train_res["num_params"],
        "student_initial_loss": train_res["initial_loss"],
        "student_final_loss": train_res["final_loss"],
        "companion_params": comp_train["num_params"],
        "verify": verify_reports,
        "mel_parity_fixture": str(fixture_path),
    }
    (root / "smoke_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="ParaMe Dyadic Brain autonomous runner")
    parser.add_argument("--phase", choices=["smoke", "probe_a2f", "1", "2", "3", "all"], required=True)
    parser.add_argument("--persistence-root", default=None, help="Override Drive/local persistence dir")
    parser.add_argument("--max-shards", type=int, default=None)
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--skip-video-tracks", action="store_true")
    parser.add_argument("--smoke-upload-hf", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    root = Path(args.persistence_root) if args.persistence_root else mount_drive_or_local()

    if args.phase == "smoke":
        res = run_smoke_test(root, upload_to_hf=args.smoke_upload_hf)
        print(json.dumps(res, indent=2))
        return 0 if res["passed"] else 1

    ds_sync, model_sync, secrets = build_sync_clients(root)
    logger.info("Secrets presence: %s | DS=%s | MODEL=%s", secrets.safe_summary(), ds_sync.repo_id, model_sync.repo_id)

    if args.phase == "probe_a2f":
        from ml.data_factory.a2f_teacher import Audio2FaceV3Teacher
        from ml.data_factory.pipeline import _run_a2f_sanity_probe
        import torch

        teacher = Audio2FaceV3Teacher(
            hf_token=secrets.hf_token,
            cache_dir=str(root / "hf_cache"),
            device="cuda" if torch.cuda.is_available() else "cpu",
        )
        stats = _run_a2f_sanity_probe(teacher)
        print(json.dumps(stats, indent=2))
        return 0

    shards_dir = root / "shards"

    if args.phase in ("1", "all"):
        wd1 = CUBudgetWatchdog("phase1_data")
        wd1.install_signal_handlers()
        res1 = run_data_factory(
            "ml/configs/phase1_data.yaml",
            root,
            dataset_hf_sync=ds_sync,
            watchdog=wd1,
            webhook_url=secrets.webhook_url,
            max_shards=args.max_shards,
            hf_token=secrets.hf_token,
            skip_video_tracks=args.skip_video_tracks,
        )
        logger.info("Phase 1 result: %s", res1)
        if res1.get("status") == "watchdog_stopped":
            return 0

    # If local disk/Drive is cold on a fresh Colab session, pull verified shards directly from HF Hub!
    shard_paths = sorted(shards_dir.glob("*.parquet"))
    if not shard_paths and ds_sync.enabled:
        logger.info("Local shards empty; pulling verified shards from HF dataset %s...", ds_sync.repo_id)
        manifest = ShardManifest(shards_dir / "manifest.json", hf_sync=ds_sync)
        shard_paths = manifest.download_all_done_shards(shards_dir)
    if not shard_paths:
        raise RuntimeError(f"No verified Parquet shards found in {shards_dir} or HF dataset. Run --phase 1 first.")
    logger.info("Loaded %d verified Parquet shards for training/eval.", len(shard_paths))

    if args.phase in ("2", "all"):
        wd2 = CUBudgetWatchdog("phase2_student")
        wd2.install_signal_handlers()
        res2 = train_student(
            "ml/configs/phase2_student.yaml",
            shard_paths,
            root,
            model_hf_sync=model_sync,
            watchdog=wd2,
            webhook_url=secrets.webhook_url,
            max_steps_override=args.max_steps,
        )
        if res2.get("status") == "completed":
            student = load_student_from_checkpoint(res2["best_checkpoint_path"])
            exp_dir = root / "export" / "student"
            exported = export_dyadic_student_suite(student, exp_dir)
            reports = {
                prec: verify_dyadic_onnx(path, exported["hidden_shape"], check_size_gate=(prec == "int8"))
                for prec, path in exported["artifacts"].items()
            }
            publish_model_artifacts(
                exp_dir,
                reports,
                model_sync,
                remote_subdir="onnx/student",
                write_readme=True,
                readme_title="ParaMe Unified Dyadic Browser Avatar Brain",
            )
            send_webhook(secrets.webhook_url, f"Phase 2 complete! Reports: {json.dumps(reports)[:800]}")
        if res2.get("status") == "watchdog_stopped":
            return 0

    if args.phase in ("3", "all"):
        wd3 = CUBudgetWatchdog("phase3_companion")
        wd3.install_signal_handlers()
        comp_res = train_companion(
            "ml/configs/phase3_companion.yaml",
            shard_paths,
            root,
            model_hf_sync=model_sync,
            watchdog=wd3,
            max_steps_override=args.max_steps,
        )
        comp_model = load_companion_from_checkpoint(comp_res["checkpoint_path"])
        comp_dir = root / "export" / "companion"
        comp_exp = export_companion_suite(comp_model, comp_dir)
        comp_rep = {
            prec: verify_companion_onnx(path, comp_exp["hidden_shape"], max_size_mb=3.0 if prec == "int8" else 10.0)
            for prec, path in comp_exp["artifacts"].items()
        }
        publish_model_artifacts(
            comp_dir,
            comp_rep,
            model_sync,
            remote_subdir="onnx/companion",
            write_readme=False,
        )
        run_ablation_suite(
            "ml/configs/phase2_student.yaml",
            "ml/configs/phase3_companion.yaml",
            shard_paths,
            root,
            model_hf_sync=model_sync,
            eval_steps_override=args.max_steps,
        )
        send_webhook(secrets.webhook_url, "Phase 3 companion EoT + ablations complete!")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
