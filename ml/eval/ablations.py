"""Controlled ablation suite (lookahead, acoustic-shield under Opus+noise, FP32/FP16/INT8) + plots."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
import yaml

from ml.colab.sync import HFHubSync
from ml.data_factory.schema import DyadicSample
from ml.eval.metrics import evaluate_predictions
from ml.export.export_onnx import export_dyadic_student_suite, load_student_from_checkpoint
from ml.models.frontend import CausalLogMelExtractor
from ml.training.augment import AcousticShieldAugmenter, AcousticShieldConfig
from ml.training.dataset import split_samples_train_val
from ml.training.trainer import train_student

logger = logging.getLogger(__name__)


def _eval_onnx_on_samples(
    onnx_path: Path,
    hidden_shape: list[int],
    val_samples: list[DyadicSample],
    *,
    lookahead_frames: int,
    apply_stress: bool,
    stress_cfg: dict[str, Any],
) -> dict[str, float]:
    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    mel_ext = CausalLogMelExtractor()
    rng = np.random.default_rng(99)
    aug = AcousticShieldAugmenter(
        AcousticShieldConfig(
            enabled=apply_stress,
            prob=1.0,
            snr_db_range=(float(stress_cfg.get("snr_db", 10.0)), float(stress_cfg.get("snr_db", 10.0))),
            opus_sim_prob=1.0,
            opus_bitrate_kbps_range=(int(stress_cfg.get("opus_kbps", 16)), int(stress_cfg.get("opus_kbps", 16))),
            packet_loss_prob=1.0,
            packet_loss_rate_range=(float(stress_cfg.get("packet_loss_rate", 0.03)), float(stress_cfg.get("packet_loss_rate", 0.03))),
            use_ffmpeg_opus=False,
        )
    )

    speak_rows, listen_rows = [], []
    for s in val_samples[:80]:
        t = s.blendshapes.shape[0]
        wav = aug(s.audio_16k, rng) if apply_stress else s.audio_16k
        mel = mel_ext.extract(wav, target_frames=t + lookahead_frames)[lookahead_frames : lookahead_frames + t]
        h0 = np.zeros(hidden_shape, dtype=np.float32)
        bs, neck, _, _, _ = sess.run(
            None,
            {
                "mel_chunk": mel[None, :, :].astype(np.float32),
                "emotion": s.emotion[None, :].astype(np.float32),
                "mode": np.array([[float(s.mode)]], dtype=np.float32),
                "hidden_in": h0,
            },
        )
        m = evaluate_predictions(bs[0], neck[0], s.blendshapes, s.neck_pose, mode=s.mode)
        if s.mode == 0:
            speak_rows.append(m)
        else:
            listen_rows.append(m)

    def _avg(rows: list[dict[str, Any]], key: str) -> float:
        vals = [float(r[key]) for r in rows if key in r]
        return round(float(np.mean(vals)), 5) if vals else 0.0

    return {
        "lve_surrogate": _avg(speak_rows, "lve_surrogate"),
        "upper_face_mae": _avg(speak_rows + listen_rows, "upper_face_mae"),
        "vel_jitter": _avg(speak_rows, "vel_jitter_pred"),
        "acc_jitter": _avg(speak_rows, "acc_jitter_pred"),
        "listen_mouth_rms": _avg(listen_rows, "listen_mouth_rms"),
        "backchannel_f1": _avg(listen_rows, "backchannel_f1"),
    }


def _render_ablation_chart(results: list[dict[str, Any]], out_png: Path) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        names = [r["name"] for r in results]
        lves = [r["lve_surrogate"] for r in results]
        jitters = [r["vel_jitter"] for r in results]

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4))
        fig.patch.set_facecolor("#0B0B0A")
        for ax, vals, title in ((ax1, lves, "LVE Surrogate (lower better)"), (ax2, jitters, "Velocity Jitter (lower better)")):
            ax.set_facecolor("#131311")
            ax.bar(names, vals, color="#FF4A1C")
            ax.set_title(title, color="#F2EFE6", fontsize=10)
            ax.tick_params(axis="x", rotation=25, colors="#A3A096", labelsize=8)
            ax.tick_params(axis="y", colors="#A3A096", labelsize=8)
            for spine in ax.spines.values():
                spine.set_color("#33312C")
        plt.tight_layout()
        out_png.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(out_png, dpi=140)
        plt.close(fig)
    except Exception as exc:
        logger.warning("Could not render ablation plot: %s", exc)


def run_ablation_suite(
    phase2_cfg_path: Path | str,
    phase3_cfg_path: Path | str,
    shard_paths: list[Path | str],
    persistence_root: Path | str,
    *,
    experiments_md: Path | str = "ml/EXPERIMENTS.md",
    eval_steps_override: int | None = None,
    model_hf_sync: HFHubSync | None = None,
) -> list[dict[str, Any]]:
    p3 = yaml.safe_load(Path(phase3_cfg_path).read_text(encoding="utf-8"))
    if p3.get("ENABLE_VOICE_LORA"):
        logger.info("ENABLE_VOICE_LORA=true detected; skipping extended ablations in favor of TTS LoRA budget.")
        return []

    ab_cfg = p3.get("ablations", {})
    eval_steps = int(eval_steps_override if eval_steps_override is not None else ab_cfg.get("eval_steps", 8000))
    stress_cfg = ab_cfg.get("stress_test", {})
    out_dir = Path(persistence_root) / "ablations"
    out_dir.mkdir(parents=True, exist_ok=True)
    _train_samples, val_samples = split_samples_train_val(shard_paths, val_fraction=0.10)

    rows: list[dict[str, Any]] = []
    for exp in ab_cfg.get("experiments", []):
        name = str(exp["name"])
        lookahead = int(exp["lookahead_frames"])
        shield = bool(exp["acoustic_shield"])
        train_res = train_student(
            phase2_cfg_path,
            shard_paths,
            persistence_root,
            model_hf_sync=model_hf_sync,
            run_name=name,
            max_steps_override=eval_steps,
            use_acoustic_shield=shield,
            lookahead_override=lookahead,
        )
        model = load_student_from_checkpoint(train_res["best_checkpoint_path"])
        exported = export_dyadic_student_suite(model, out_dir / name, name_prefix=name)
        precisions = ("fp32", "fp16", "int8") if name == "abl_shield_on" else ("fp32",)
        for prec in precisions:
            metrics = _eval_onnx_on_samples(
                Path(exported["artifacts"][prec]),
                exported["hidden_shape"],
                val_samples,
                lookahead_frames=lookahead,
                apply_stress=True,
                stress_cfg=stress_cfg,
            )
            rows.append(
                {
                    "name": f"{name}_{prec}",
                    "lookahead_ms": round((lookahead / 60.0) * 1000.0, 1),
                    "acoustic_shield": shield,
                    "precision": prec.upper(),
                    "size_mb": round(Path(exported["artifacts"][prec]).stat().st_size / (1024.0 * 1024.0), 3),
                    **metrics,
                }
            )

    results_json = out_dir / "ablation_results.json"
    results_json.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    chart_png = out_dir / "ablation_chart.png"
    _render_ablation_chart(rows, chart_png)

    md_path = Path(experiments_md)
    if md_path.exists() and rows:
        lines = [
            "",
            "## Automated Ablation Results (Held-Out Val Split, Opus 16kbps + 10 dB SNR + 3% PLR)",
            "",
            "| Run | Lookahead (ms) | Shield | Precision | Size (MB) | LVE | Upper MAE | Vel Jitter | Acc Jitter | Listen Mouth RMS | Backchannel F1 |",
            "| --- | --: | --- | --- | --: | --: | --: | --: | --: | --: | --: |",
        ]
        for r in rows:
            lines.append(
                f"| `{r['name']}` | {r['lookahead_ms']} | {'On' if r['acoustic_shield'] else 'Off'} | "
                f"{r['precision']} | {r['size_mb']} | {r['lve_surrogate']} | {r['upper_face_mae']} | "
                f"{r['vel_jitter']} | {r['acc_jitter']} | {r['listen_mouth_rms']} | {r['backchannel_f1']} |"
            )
        md_path.write_text(md_path.read_text(encoding="utf-8") + "\n".join(lines) + "\n", encoding="utf-8")

    if model_hf_sync and model_hf_sync.enabled:
        model_hf_sync.upload_file(results_json, "ablations/ablation_results.json", "publish ablation results")
        if chart_png.exists():
            model_hf_sync.upload_file(chart_png, "ablations/ablation_chart.png", "publish ablation chart")
        if md_path.exists():
            model_hf_sync.upload_file(md_path, "EXPERIMENTS.md", "publish updated experiments ledger")
    return rows
