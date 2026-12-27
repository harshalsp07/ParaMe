# ParaMe Dyadic Brain — Experiments & Ablations Log

> Updated automatically by `ml/eval/ablations.py` and `ml/export/verify_onnx.py`.

## Zero-CU Smoke Test Benchmarks (Local CPU — 2026-12-26)

- Synthetic 10s speaking ($m=0$) + listening ($m=1$) shard verified (`smoke_000.parquet`), auto-resumed checkpoint verified at `step=10`.
- Student initial -> final loss (fresh 10 steps): `2.8292` -> `2.7408`.
- Pure weight-only FP16+Cast and UINT8 `DequantizeLinear` eliminated chunk-size batch-vs-streaming drift across all 59 outputs (verified `< 6e-6` under `ORT_ENABLE_BASIC`; runtime `ORT_ENABLE_ALL` blendshape diff `4.62e-4`).

| Run ID | Model | Params | Precision | Size (MB) | Max Batch-vs-Stream Diff | Latency (ms/frame, 1T CPU) | NaN Checks | ORT-Web Op Check | Gate |
| --- | --- | --: | --- | --: | --: | --: | --- | --- | --- |
| `smoke_student` | `DyadicAvatarBrain` | 5,049,131 | FP32 | 19.290 | `4.49e-6` | 1.066 ms | PASS (4/4) | PASS (0 unsupported) | PASS |
| `smoke_student` | `DyadicAvatarBrain` | 5,049,131 | FP16 | 9.685 | `5.13e-6` | 1.068 ms | PASS (4/4) | PASS (0 unsupported) | PASS |
| `smoke_student` | `DyadicAvatarBrain` | 5,049,131 | **INT8** | **4.884** | **`5.96e-6`** | **1.174 ms** | PASS (4/4) | PASS (0 unsupported) | **PASS** |
| `smoke_companion` | `TinyUserEmotionEoT` | 239,721 | FP32 | 0.929 | `7.15e-7` | — | PASS | PASS (0 unsupported) | PASS |
| `smoke_companion` | `TinyUserEmotionEoT` | 239,721 | **INT8** | **0.258** | **`7.15e-7`** | — | PASS | PASS (0 unsupported) | **PASS** |

## Ablation Matrix (Phase 4 — Budget <= 30 CUs)

Controlled experiments to populate after A100 Phase 2/3 training (`python -m ml.colab.run_phase --phase 3`):

| Experiment | Lookahead | Acoustic-Shield | Precision | LVE | Upper-Face MAE | Vel Jitter | Acc Jitter | Listen Mouth RMS | Backchannel F1 |
| --- | --: | --- | --- | --: | --: | --: | --: | --: | --: |
| `abl_lookahead_40ms` | 33 ms (2f) | On | FP32 | — | — | — | — | — | — |
| `abl_lookahead_80ms` | 83 ms (5f) | On | FP32 | — | — | — | — | — | — |
| `abl_clean_no_shield` | 67 ms (4f) | Off | FP32 | — | — | — | — | — | — |
| `abl_shield_on` | 67 ms (4f) | On | FP32/FP16/INT8 | — | — | — | — | — | — |
