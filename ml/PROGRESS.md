# ParaMe Dyadic Brain — Progress Ledger

> Last updated: **2026-12-27** (Base commit `187149f`, Colab L4 session stopped & terminated cleanly)
> Total Colab CU budget: **200 CUs** (Phase 1 data <= 65, Phase 2 student <= 65, Phase 3 companion/eval <= 55, reserve = 15)
> HF Dataset Repo: `harshalsap/parame` (`datasets/harshalsap/parame`, `private=False`, `83` verified shards = `939.41 MB`, `sha=3d9a59d0d64d3b49f9f2e5f3cbb793b305a39db5`)
> HF Model Repo: `harshalsap/parame` (`harshalsap/parame`, `private=False`, pipeline bundle at `code/parame_ml.tar.gz`, `logs/phase1.log`)

## Current Status

| Phase | Description | Status | CUs Used | Notes |
| --- | --- | --- | --: | --- |
| Phase 0 | Codebase Audit & Rig Contract | DONE | 0.0 | Locked `RIG_CONTRACT.md`, `rig_schema.json`, `mel_frontend.json`. |
| Phase 1 | Colab Continuity Layer & Watchdog | DONE | 0.0 | `sync.py` hardened (`repo_info` check before `create_repo`, `download_all_done_shards`). Notebooks pull `code/parame_ml.tar.gz` from `harshalsap/parame`. |
| Phase 2 | Teacher Pseudo-Label Factory | **STOPPED AT 83/95 (87%)** | ~11.6 est. | All 5 speaking/HDTF corpora 100% done (`79/79` shards, `4,234` accepted, `500` rejected, `882.89 MB`). `seamless_dyadic` stopped at `4/16` shards (`120` accepted, `56.52 MB`, `m=1`). Span `16:21:00–18:45:25 UTC` (`144.4 min` on NVIDIA L4; ~4.8 CU/h est., slightly higher incl. setup/probe). `manifest.json` exact-matches all `83` repo Parquet files (`all_done=True`). |
| Phase 3 | Causal Streaming Student + Export | **RUNNING (MODAL A10)** | Modal `ap-857WCmLyd0Dq8uW9mctgga` | Detached cloud run (`modal run --detach ml/modal_train.py`, `NVIDIA A10`, native `bf16`, `60,000` steps + FP32/FP16/INT8 ONNX). `83` shards (`939.4 MB`) cached on `parame-weights:/vol/dyadic_brain/shards/`; split `train=3,945 (m0=3,840, m1=105) / val=409 (m0=394, m1=15)`. Checkpoints every 3 min to `parame-weights` + HF upload via `parame-hf`. |
| Phase 4 | Companion EoT + Ablations | **QUEUED IN SAME RUN** | — | Runs immediately after Phase 2 inside `ap-857WCmLyd0Dq8uW9mctgga` (`25,000` steps + FP32/FP16/INT8 ONNX + `2,000`-step controlled ablations). |
| Phase 5 | ParaMe Frontend Integration | DONE | 0.0 | Gated behind `NEXT_PUBLIC_DYADIC_BRAIN=true`. |
| Gate | Zero-CU Smoke Test + Solver Tests | **PASSED** | 0.0 | All 5 ONNX models pass size (`4.884 MB` student INT8, `0.258 MB` companion INT8), parity (`<= 5.96e-6`), latency (`<= 1.71 ms/frame` CPU 1T), NaN stress, ORT-Web ops; `pytest` `8/8` passed; `GPUNormalEqBlendshapeSolver` & `companion_labels` tests passed. |
| Exec | Live Colab L4 Session | **TERMINATED** | — | Terminated via Colab Manage Sessions (`No active sessions` verified). Zero idle CUs burning. |

## Phase 1 Saved Shard Inventory (`datasets/harshalsap/parame`)

| Corpus | Mode | Shards | Accepted | Rejected | Size (MB) | Window (UTC) |
| --- | :-: | --: | --: | --: | --: | --- |
| `expresso` (`ylacombe/expresso`) | `0` | `24/24` | `1,726` | `10` | `388.53` | `16:21:00–16:42:28` |
| `cremad` (`mteb/crema-d`) | `0` | `15/15` | `1,413` | `21` | `141.05` | `16:43:44–16:59:18` |
| `ravdess` (`birgermoell/ravdess`) | `0` | `10/10` | `254` | `402` | `58.87` | `17:01:49–17:25:02` |
| `indian_en_nptel` (`skbose/indian-english-nptel-v0`) | `0` | `18/18` | `553` | `67` | `170.55` | `17:26:03–17:41:37` |
| `hdtf_pose` (`saeed-5959/hdtf`) | `0` | `12/12` | `288` | `0` | `123.89` | `17:44:37–18:17:33` |
| `seamless_dyadic` (`facebook/seamless-interaction`) | `1` | `4/16` | `120` | `0` | `56.52` | `18:28:10–18:45:25` |
| **Total** | — | **`83/95`** | **`4,354`** | **`500`** | **`939.41`** | **`144.4 min`** |

## Resume & Artifacts

- Pipeline bundle: `harshalsap/parame` -> `code/parame_ml.tar.gz` (`85,209 B`, zero secrets verified)
- Master notebook: `harshalsap/parame` -> `notebooks/00_Master_Autonomous_Runner.ipynb`
- Logs: `harshalsap/parame` -> `logs/phase1.log` (`1.42 MB`, covers the 79 speaking+HDTF shards)
- Dataset write-check: `datasets/harshalsap/parame` -> `meta/healthcheck.json`
- To resume later:
  1. Either top up `seamless_dyadic` (`0004`–`0015`) or proceed straight to **Phase 2 (student training + FP32/FP16/INT8 ONNX export)** using the `83` committed shards (`4,234` speaking/pose + `120` dyadic listening clips):
     `python -m ml.colab.run_phase --phase 2 --persistence-root /content/parame_dyadic_brain`
  2. Flip `datasets/harshalsap/parame` and `harshalsap/parame` to private on HF if unintendedly public.
