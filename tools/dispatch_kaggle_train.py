"""Offload voice training to Kaggle Dual-T4 (30 GPU-hr/wk free) with strict private enforcement."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def build_kernel_metadata(
    *,
    username: str,
    slug: str,
    title: str,
    is_private: bool = True,
    enable_gpu: bool = True,
) -> dict[str, Any]:
    """Build Kaggle kernel-metadata.json; hard-rejects public training kernels."""
    if is_private is not True:
        raise ValueError("Kaggle voice training kernels must have is_private=True")
    clean_user = username.strip()
    clean_slug = slug.strip()
    if not clean_user or not clean_slug:
        raise ValueError("username and slug are required")
    return {
        "id": f"{clean_user}/{clean_slug}",
        "title": title.strip() or clean_slug,
        "code_file": "kaggle_train_voice.ipynb",
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": bool(enable_gpu),
        "enable_internet": True,
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
    }


def dispatch_kaggle_train(notebook_path: Path, *, slug: str, title: str) -> dict[str, Any]:
    username = os.environ.get("KAGGLE_USERNAME", "").strip()
    if not username or not os.environ.get("KAGGLE_KEY", "").strip():
        raise RuntimeError("KAGGLE_USERNAME and KAGGLE_KEY must be configured")
    metadata = build_kernel_metadata(
        username=username,
        slug=slug,
        title=title,
        is_private=True,
    )
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        (stage / "kaggle_train_voice.ipynb").write_bytes(notebook_path.read_bytes())
        (stage / "kernel-metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        res = subprocess.run(["kaggle", "kernels", "push", "-p", str(stage)], check=True, capture_output=True, text=True)
    return {"kernel_id": metadata["id"], "stdout": res.stdout.strip()}
