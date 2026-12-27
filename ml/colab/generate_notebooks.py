"""Generates thin, unattended nbformat-v4 Colab notebooks inside ml/notebooks/."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _md(text: str) -> dict[str, Any]:
    return {"cell_type": "markdown", "metadata": {}, "source": text.splitlines(keepends=True)}


def _code(text: str) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": text.splitlines(keepends=True),
    }


def _notebook(cells: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.12"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


SETUP_CELL = """\
# @title 1. Mount Drive, Load Colab Secrets & Fetch Audited ParaMe ml/ Pipeline
import os, tarfile
from pathlib import Path
from google.colab import drive, userdata

drive.mount('/content/drive', force_remount=False)
for key in ['HF_TOKEN', 'HF_DATASET_REPO', 'HF_MODEL_REPO', 'WANDB_API_KEY', 'WEBHOOK_URL']:
    try:
        val = userdata.get(key)
        if val:
            os.environ[key] = val
            print(f'Loaded secret: {key}')
    except Exception:
        print(f'Optional secret not set: {key}')

os.environ.setdefault('HF_DATASET_REPO', 'harshalsap/parame')
os.environ.setdefault('HF_MODEL_REPO', 'harshalsap/parame')

REPO_DIR = Path('/content/ParaMe')
REPO_DIR.mkdir(parents=True, exist_ok=True)
!pip install -q huggingface_hub
from huggingface_hub import hf_hub_download
bundle_path = hf_hub_download(
    repo_id=os.environ['HF_MODEL_REPO'],
    filename='code/parame_ml.tar.gz',
    repo_type='model',
    token=os.environ.get('HF_TOKEN') or None,
    force_download=True,
)
with tarfile.open(bundle_path, 'r:gz') as tf:
    tf.extractall(REPO_DIR)
%cd /content/ParaMe
!nvidia-smi || true
"""

INSTALL_BASE_CELL = """\
# @title 2. Install Python & System Dependencies (CUDA ORT + ffmpeg + MediaPipe)
!apt-get -qq update && apt-get -qq install -y ffmpeg > /dev/null
!pip install -q torch torchvision torchaudio numpy scipy pyyaml pyarrow soundfile \\
    huggingface_hub onnx onnxruntime-gpu onnxscript matplotlib datasets librosa \\
    mediapipe opencv-python-headless transformers webdataset wandb
"""


def generate_all(out_dir: Path | str = "ml/notebooks") -> list[Path]:
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)

    notebooks: dict[str, dict[str, Any]] = {
        "00_Smoke_Test.ipynb": _notebook([
            _md("# ParaMe Dyadic Brain — Zero-CU Smoke Test\nRun on CPU or free T4 **before** launching any A100 job.\nVerifies: 10s shard -> manifest -> 10 student train steps -> ONNX FP32/FP16/INT8 -> streaming vs batch parity (< 1e-3) -> ORT-Web ops -> NaN safety -> latency.\n"),
            _code(SETUP_CELL),
            _code(INSTALL_BASE_CELL),
            _code("# @title 3. Run Zero-CU Smoke Test & Unit Tests\n!python -m pytest ml/tests/test_dyadic_pipeline.py -v\n!python -m ml.colab.run_phase --phase smoke\n"),
        ]),
        "01_Phase1_Data_Factory.ipynb": _notebook([
            _md("# ParaMe Dyadic Brain — Phase 1 Teacher Pseudo-Label Factory (A100 80GB, <= 65 CUs)\nUses official Hugging Face `nvidia/Audio2Face-3D-v3.0` (`network.onnx` + GPU normal-equation blendshape solver on `bs_skin_{Claire,James,Mark}.npz`) + MediaPipe Face Landmarker on HDTF (speaking head pose/gaze) and Meta Seamless Interaction (real dyadic listening `m=1`). **Audio2Emotion is strictly blocked.**\nResumes automatically from `manifest.json` on Drive / `datasets/harshalsap/parame`.\n"),
            _code(SETUP_CELL),
            _code(INSTALL_BASE_CELL),
            _code("# @title 3. Probe Audio2Face-3D v3.0 ONNX & Download MediaPipe task\n!wget -q -O /content/drive/MyDrive/parame_dyadic_brain/face_landmarker.task https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task || true\n!python -m ml.colab.run_phase --phase probe_a2f --persistence-root /content/drive/MyDrive/parame_dyadic_brain\n"),
            _code("# @title 4. Run Resumable Phase 1 Data Factory\n!python -m ml.colab.run_phase --phase 1 --persistence-root /content/drive/MyDrive/parame_dyadic_brain\n"),
        ]),
        "02_Phase2_Student_Train.ipynb": _notebook([
            _md("# ParaMe Dyadic Brain — Phase 2 Noise-Robust Causal Student Training (A100 80GB, <= 65 CUs)\nCheckpoints every 10 minutes to Google Drive + async push to `harshalsap/parame`. Auto-resumes from `checkpoint_latest.pt`.\nExports FP32/FP16/INT8 ONNX and publishes verified artifacts to `harshalsap/parame/onnx/student/`.\n"),
            _code(SETUP_CELL),
            _code(INSTALL_BASE_CELL),
            _code("# @title 3. Run Resumable Phase 2 Training & ONNX Export\n!python -m ml.colab.run_phase --phase 2 --persistence-root /content/drive/MyDrive/parame_dyadic_brain\n"),
        ]),
        "03_Phase3_Companion_And_Eval.ipynb": _notebook([
            _md("# ParaMe Dyadic Brain — Phase 3 Companion EoT + Ablations (A100, <= 55 CUs)\nTrains the < 3 MB Tiny User-Emotion + VAD + End-of-Turn / Backchannel predictor (`onnx/companion/`) and runs the held-out val ablation suite logged to `ml/EXPERIMENTS.md`.\n"),
            _code(SETUP_CELL),
            _code(INSTALL_BASE_CELL),
            _code("# @title 3. Run Phase 3 Companion Training & Ablation Suite\n!python -m ml.colab.run_phase --phase 3 --persistence-root /content/drive/MyDrive/parame_dyadic_brain\n"),
        ]),
        "00_Master_Autonomous_Runner.ipynb": _notebook([
            _md("# ParaMe Unified Dyadic Brain — Master Unattended Runner (Budget <= 200 CUs)\nDefaults to `HF_DATASET_REPO=harshalsap/parame` and `HF_MODEL_REPO=harshalsap/parame`.\nEnable **Colab Background Execution**, set `HF_TOKEN` in Colab Secrets, and hit **Runtime -> Run all**.\nIf Colab disconnects, simply hit **Runtime -> Run all** again: every verified shard and checkpoint resumes automatically.\n"),
            _code(SETUP_CELL),
            _code(INSTALL_BASE_CELL),
            _code("# @title 3. Gate: Zero-CU Smoke Test + A2F-3D v3.0 Probe\n!python -m pytest ml/tests/test_dyadic_pipeline.py -q\n!python -m ml.colab.run_phase --phase smoke\n!python -m ml.colab.run_phase --phase probe_a2f --persistence-root /content/drive/MyDrive/parame_dyadic_brain\n"),
            _code("# @title 4. Run All Phases with CU Watchdog & Auto-Resume\n!python -m ml.colab.run_phase --phase all --persistence-root /content/drive/MyDrive/parame_dyadic_brain\n"),
        ]),
    }

    written: list[Path] = []
    for filename, nb in notebooks.items():
        path = dest / filename
        path.write_text(json.dumps(nb, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    paths = generate_all()
    print(f"Generated {len(paths)} notebooks:", [str(p) for p in paths])
