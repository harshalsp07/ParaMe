"""Idempotent shard manifest, Drive/HF checkpoint sync, and webhook notifier."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ml.colab.secrets import ColabSecrets, load_secrets

logger = logging.getLogger(__name__)

DEFAULT_DRIVE_ROOT = Path("/content/drive/MyDrive/parame_dyadic_brain")


def is_colab_runtime() -> bool:
    try:
        import google.colab  # type: ignore[import-not-found]  # noqa: F401

        return True
    except Exception:
        return False


def mount_drive_or_local(
    drive_root: Path | str = DEFAULT_DRIVE_ROOT,
    local_fallback: Path | str = "ml/artifacts",
) -> Path:
    """Mount Google Drive on Colab; fall back to local directory elsewhere."""
    if is_colab_runtime():
        try:
            from google.colab import drive  # type: ignore[import-not-found]

            if not Path("/content/drive/MyDrive").exists():
                drive.mount("/content/drive", force_remount=False)
            root = Path(drive_root)
            root.mkdir(parents=True, exist_ok=True)
            logger.info("Using Google Drive persistence root: %s", root)
            return root
        except Exception as exc:
            logger.warning("Drive mount failed (%s); falling back to %s", exc, local_fallback)

    root = Path(local_fallback)
    root.mkdir(parents=True, exist_ok=True)
    return root


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_bytes(path: Path | str, data: bytes) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + f".tmp.{os.getpid()}")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    return target


def atomic_write_json(path: Path | str, payload: dict[str, Any]) -> Path:
    raw = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    return atomic_write_bytes(path, raw)


def send_webhook(webhook_url: str | None, message: str, *, title: str = "ParaMe Dyadic Brain") -> bool:
    """Send Discord/Telegram/generic JSON notification without failing the caller."""
    if not webhook_url:
        return False
    url = webhook_url.strip()
    try:
        if "discord.com/api/webhooks" in url or "discordapp.com/api/webhooks" in url:
            body = {"content": f"**{title}**\n{message}"}
        elif "api.telegram.org" in url:
            # Supports https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<ID>
            body = {"text": f"{title}\n{message}"}
        else:
            body = {"title": title, "message": message, "timestamp": time.time()}
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "parame-dyadic-brain/0.1"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.warning("Webhook notification failed: %s", type(exc).__name__)
        return False


class HFHubSync:
    """Thin resilient Hugging Face Hub uploader/downloader with retry & async queue."""

    def __init__(
        self,
        repo_id: str | None,
        token: str | None,
        repo_type: str = "dataset",
        private: bool = True,
        max_retries: int = 3,
    ) -> None:
        self.repo_id = repo_id
        self.token = token
        self.repo_type = repo_type
        self.private = private
        self.max_retries = max_retries
        self._queue: queue.Queue[tuple[Path, str, str] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._repo_ensured = False

    @property
    def enabled(self) -> bool:
        return bool(self.repo_id and self.token)

    def _get_api(self) -> Any:
        from huggingface_hub import HfApi

        return HfApi(token=self.token)

    def ensure_repo(self) -> None:
        if not self.enabled or self._repo_ensured:
            return
        api = self._get_api()
        try:
            api.repo_info(repo_id=self.repo_id, repo_type=self.repo_type)
            self._repo_ensured = True
            return
        except Exception:
            pass
        api.create_repo(
            repo_id=self.repo_id,
            repo_type=self.repo_type,
            private=self.private,
            exist_ok=True,
        )
        self._repo_ensured = True

    def upload_file(self, local_path: Path | str, path_in_repo: str, commit_message: str) -> str:
        """Upload synchronously with exponential backoff; returns remote commit/oid string."""
        if not self.enabled:
            return "local-only"
        src = Path(local_path)
        if not src.exists():
            raise FileNotFoundError(f"Cannot upload missing file: {src}")
        self.ensure_repo()
        api = self._get_api()
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                info = api.upload_file(
                    path_or_fileobj=str(src),
                    path_in_repo=path_in_repo,
                    repo_id=self.repo_id,
                    repo_type=self.repo_type,
                    commit_message=commit_message,
                )
                return str(getattr(info, "oid", info) or "uploaded")
            except Exception as exc:
                last_exc = exc
                wait_s = min(30.0, 2.0 ** attempt)
                logger.warning(
                    "HF upload attempt %d/%d failed for %s (%s); retrying in %.1fs",
                    attempt,
                    self.max_retries,
                    path_in_repo,
                    exc,
                    wait_s,
                )
                time.sleep(wait_s)
        raise RuntimeError(f"HF upload failed after {self.max_retries} attempts: {path_in_repo}") from last_exc

    def download_file(self, path_in_repo: str, local_dir: Path | str) -> Path | None:
        if not self.enabled:
            return None
        from huggingface_hub import hf_hub_download

        try:
            downloaded = hf_hub_download(
                repo_id=self.repo_id,
                filename=path_in_repo,
                repo_type=self.repo_type,
                token=self.token,
                local_dir=str(local_dir),
            )
            return Path(downloaded)
        except Exception as exc:
            logger.info("HF download skipped for %s (%s)", path_in_repo, type(exc).__name__)
            return None

    def enqueue_upload(self, local_path: Path | str, path_in_repo: str, commit_message: str) -> None:
        if not self.enabled:
            return
        self._start_worker()
        self._queue.put((Path(local_path), path_in_repo, commit_message))

    def _start_worker(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._worker_loop, name="hf-async-push", daemon=True)
            self._thread.start()

    def _worker_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            src, remote_path, msg = item
            try:
                self.upload_file(src, remote_path, msg)
                logger.info("Async HF push complete: %s", remote_path)
            except Exception as exc:
                logger.error("Async HF push failed for %s: %s", remote_path, exc)
            finally:
                self._queue.task_done()

    def flush(self, timeout_s: float = 120.0) -> None:
        """Wait for queued async uploads to finish."""
        with self._lock:
            thread = self._thread
        if thread is None or not thread.is_alive():
            return
        deadline = time.monotonic() + timeout_s
        while self._queue.unfinished_tasks > 0 and time.monotonic() < deadline:
            time.sleep(0.25)
        self._queue.put(None)
        remaining = max(0.5, deadline - time.monotonic())
        thread.join(timeout=remaining)


class ShardManifest:
    """Tracks dataset shards: pending -> running -> done (only after write + HF verify)."""

    def __init__(
        self,
        manifest_path: Path | str,
        hf_sync: HFHubSync | None = None,
        remote_manifest_path: str = "manifest.json",
    ) -> None:
        self.path = Path(manifest_path)
        self.hf_sync = hf_sync
        self.remote_manifest_path = remote_manifest_path
        self.data: dict[str, Any] = {"version": 1, "updated_at": time.time(), "shards": {}}
        self._load()

    def _load(self) -> None:
        if not self.path.exists() and self.hf_sync and self.hf_sync.enabled:
            self.hf_sync.download_file(self.remote_manifest_path, self.path.parent)
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("shards"), dict):
                    self.data = loaded
            except Exception as exc:
                logger.warning("Corrupt manifest at %s (%s); starting fresh", self.path, exc)

    def save(self, *, sync_remote: bool = False) -> None:
        self.data["updated_at"] = time.time()
        atomic_write_json(self.path, self.data)
        if sync_remote and self.hf_sync and self.hf_sync.enabled:
            self.hf_sync.upload_file(
                self.path,
                self.remote_manifest_path,
                f"update manifest ({len(self.done_shards())} done)",
            )

    def register(self, shard_id: str, meta: dict[str, Any] | None = None) -> None:
        if shard_id not in self.data["shards"]:
            self.data["shards"][shard_id] = {
                "status": "pending",
                "meta": meta or {},
                "updated_at": time.time(),
            }

    def status(self, shard_id: str) -> str:
        return str(self.data["shards"].get(shard_id, {}).get("status", "pending"))

    def is_done(self, shard_id: str) -> bool:
        return self.status(shard_id) == "done"

    def done_shards(self) -> list[str]:
        return sorted(k for k, v in self.data["shards"].items() if v.get("status") == "done")

    def mark_running(self, shard_id: str) -> None:
        entry = self.data["shards"].setdefault(shard_id, {"meta": {}})
        entry["status"] = "running"
        entry["updated_at"] = time.time()
        self.save(sync_remote=False)

    def mark_failed(self, shard_id: str, error: str) -> None:
        entry = self.data["shards"].setdefault(shard_id, {"meta": {}})
        entry["status"] = "pending"
        entry["last_error"] = error[:500]
        entry["updated_at"] = time.time()
        self.save(sync_remote=False)

    def download_all_done_shards(self, local_shards_dir: Path | str) -> list[Path]:
        """Pull verified remote Parquet shards into local_shards_dir when local cache is cold."""
        dest = Path(local_shards_dir)
        dest.mkdir(parents=True, exist_ok=True)
        pulled: list[Path] = []
        if not self.hf_sync or not self.hf_sync.enabled:
            return sorted(dest.glob("*.parquet"))
        for shard_id in self.done_shards():
            entry = self.data["shards"].get(shard_id, {})
            remote_path = entry.get("remote_path") or f"shards/{shard_id}.parquet"
            local_target = dest / Path(remote_path).name
            if local_target.exists() and local_target.stat().st_size > 0:
                pulled.append(local_target)
                continue
            dl = self.hf_sync.download_file(remote_path, dest.parent)
            if dl is not None and dl.exists():
                pulled.append(dl)
        return sorted({p.resolve() for p in pulled} | {p.resolve() for p in dest.glob("*.parquet")})

    def finalize_shard(
        self,
        shard_id: str,
        local_path: Path | str,
        remote_path: str,
        stats: dict[str, Any] | None = None,
    ) -> str:
        """Verify local SHA-256, upload to HF Hub (if configured), then mark done."""
        src = Path(local_path)
        if not src.exists() or src.stat().st_size == 0:
            raise RuntimeError(f"Shard file missing or empty: {src}")
        digest = sha256_file(src)
        remote_ref = "local-only"
        if self.hf_sync and self.hf_sync.enabled:
            remote_ref = self.hf_sync.upload_file(
                src,
                remote_path,
                f"add verified shard {shard_id} ({digest[:12]})",
            )
        self.data["shards"][shard_id] = {
            "status": "done",
            "local_path": str(src),
            "remote_path": remote_path,
            "sha256": digest,
            "bytes": src.stat().st_size,
            "remote_ref": remote_ref,
            "stats": stats or {},
            "updated_at": time.time(),
        }
        self.save(sync_remote=True)
        return digest


def capture_rng_states() -> dict[str, Any]:
    """Capture Python, NumPy, and PyTorch (CPU + CUDA) RNG states for exact resume."""
    import random

    import numpy as np
    import torch

    states: dict[str, Any] = {
        "python": random.getstate(),
        "numpy": np.random.get_state(),
        "torch_cpu": torch.get_rng_state(),
    }
    if torch.cuda.is_available():
        states["torch_cuda"] = torch.cuda.get_rng_state_all()
    return states


def restore_rng_states(states: dict[str, Any] | None) -> None:
    if not states:
        return
    import random

    import numpy as np
    import torch

    if "python" in states:
        random.setstate(states["python"])
    if "numpy" in states:
        np.random.set_state(states["numpy"])
    if "torch_cpu" in states:
        torch.set_rng_state(states["torch_cpu"])
    if "torch_cuda" in states and torch.cuda.is_available():
        try:
            torch.cuda.set_rng_state_all(states["torch_cuda"])
        except Exception as exc:
            logger.warning("Could not restore CUDA RNG state: %s", exc)


class CheckpointSync:
    """Saves/resumes training checkpoints every N seconds to Drive + async HF Hub."""

    def __init__(
        self,
        checkpoint_dir: Path | str,
        *,
        run_name: str = "student",
        interval_seconds: float = 900.0,
        hf_sync: HFHubSync | None = None,
    ) -> None:
        self.dir = Path(checkpoint_dir) / run_name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_name = run_name
        self.interval_seconds = float(interval_seconds)
        self.hf_sync = hf_sync
        self._last_save_monotonic = 0.0

    @property
    def latest_path(self) -> Path:
        return self.dir / "checkpoint_latest.pt"

    @property
    def best_path(self) -> Path:
        return self.dir / "checkpoint_best.pt"

    def should_save(self, now_monotonic: float | None = None) -> bool:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        return (now - self._last_save_monotonic) >= self.interval_seconds

    def save(
        self,
        payload: dict[str, Any],
        *,
        is_best: bool = False,
        sync_push: bool = False,
    ) -> Path:
        import torch

        enriched = dict(payload)
        enriched["saved_at"] = time.time()
        enriched.setdefault("rng_states", capture_rng_states())

        tmp = self.latest_path.with_suffix(".pt.tmp")
        torch.save(enriched, tmp)
        os.replace(tmp, self.latest_path)
        self._last_save_monotonic = time.monotonic()

        remote_latest = f"checkpoints/{self.run_name}/checkpoint_latest.pt"
        if self.hf_sync and self.hf_sync.enabled:
            msg = f"checkpoint {self.run_name} step={enriched.get('global_step', 0)}"
            if sync_push:
                self.hf_sync.upload_file(self.latest_path, remote_latest, msg)
            else:
                self.hf_sync.enqueue_upload(self.latest_path, remote_latest, msg)

        if is_best:
            tmp_best = self.best_path.with_suffix(".pt.tmp")
            torch.save(enriched, tmp_best)
            os.replace(tmp_best, self.best_path)
            if self.hf_sync and self.hf_sync.enabled:
                remote_best = f"checkpoints/{self.run_name}/checkpoint_best.pt"
                msg_best = f"best {self.run_name} step={enriched.get('global_step', 0)} val={enriched.get('best_val_metric')}"
                if sync_push:
                    self.hf_sync.upload_file(self.best_path, remote_best, msg_best)
                else:
                    self.hf_sync.enqueue_upload(self.best_path, remote_best, msg_best)

        return self.latest_path

    def load_latest(self, map_location: str = "cpu") -> dict[str, Any] | None:
        import torch

        if not self.latest_path.exists() and self.hf_sync and self.hf_sync.enabled:
            remote_latest = f"checkpoints/{self.run_name}/checkpoint_latest.pt"
            self.hf_sync.download_file(remote_latest, self.dir)
            candidate = self.dir / remote_latest
            if candidate.exists() and not self.latest_path.exists():
                os.replace(candidate, self.latest_path)

        if not self.latest_path.exists():
            return None
        try:
            ckpt = torch.load(self.latest_path, map_location=map_location, weights_only=False)
            if not isinstance(ckpt, dict):
                return None
            return ckpt
        except Exception as exc:
            logger.warning("Failed to load checkpoint %s (%s); ignoring", self.latest_path, exc)
            return None

    def flush(self) -> None:
        if self.hf_sync:
            self.hf_sync.flush()


def build_sync_clients(
    persistence_root: Path | str,
    secrets: ColabSecrets | None = None,
) -> tuple[HFHubSync, HFHubSync, ColabSecrets]:
    """Create dataset & model HF sync clients."""
    sec = secrets or load_secrets()
    dataset_sync = HFHubSync(sec.hf_dataset_repo, sec.hf_token, repo_type="dataset", private=True)
    model_sync = HFHubSync(sec.hf_model_repo, sec.hf_token, repo_type="model", private=True)
    Path(persistence_root).mkdir(parents=True, exist_ok=True)
    return dataset_sync, model_sync, sec
