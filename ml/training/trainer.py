"""Resumable Phase 2 student trainer (EMA, AMP bf16/fp16, real val split, Drive/HF checkpointing)."""

from __future__ import annotations

import copy
import logging
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.utils.data import DataLoader, WeightedRandomSampler
import yaml

from ml.colab.sync import CheckpointSync, HFHubSync, restore_rng_states, send_webhook
from ml.colab.watchdog import CUBudgetWatchdog
from ml.models.dyadic_student import DyadicAvatarBrain, DyadicBrainConfig
from ml.training.augment import AcousticShieldAugmenter, AcousticShieldConfig
from ml.training.dataset import DyadicShardDataset, split_samples_train_val
from ml.training.losses import DyadicCompositeLoss, DyadicLossWeights

logger = logging.getLogger(__name__)


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def resolve_amp_dtype(device: torch.device, amp_requested: bool) -> tuple[bool, torch.dtype, bool]:
    """Return `(use_amp, autocast_dtype, use_grad_scaler)`.

    Ampere+ (A100/L4/H100) uses native bf16 with no GradScaler; older GPUs (T4/V100) use fp16 + GradScaler.
    """
    if not amp_requested or device.type != "cuda":
        return False, torch.float32, False
    major, _minor = torch.cuda.get_device_capability(device)
    if major >= 8:
        return True, torch.bfloat16, False
    return True, torch.float16, True


class ModelEMA:
    """Exponential Moving Average shadow weights for smoother, jitter-free avatar motion."""

    def __init__(self, model: torch.nn.Module, decay: float = 0.999) -> None:
        self.decay = decay
        self.shadow = copy.deepcopy(model).eval()
        for p in self.shadow.parameters():
            p.requires_grad_(False)

    @torch.no_grad()
    def update(self, model: torch.nn.Module) -> None:
        d = self.decay
        for sp, mp in zip(self.shadow.parameters(), model.parameters()):
            sp.data.mul_(d).add_(mp.data, alpha=1.0 - d)
        for sb, mb in zip(self.shadow.buffers(), model.buffers()):
            sb.data.copy_(mb.data)

    def state_dict(self) -> dict[str, Any]:
        return self.shadow.state_dict()

    def load_state_dict(self, state: dict[str, Any]) -> None:
        self.shadow.load_state_dict(state)


def _cosine_lr(step: int, warmup_steps: int, max_steps: int, max_lr: float, min_lr: float) -> float:
    if step < warmup_steps:
        return max_lr * float(step + 1) / float(max(1, warmup_steps))
    if step >= max_steps:
        return min_lr
    progress = float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))
    return min_lr + 0.5 * (max_lr - min_lr) * (1.0 + math.cos(math.pi * progress))


def _build_balanced_sampler(dataset: DyadicShardDataset, speaking_ratio: float) -> WeightedRandomSampler | None:
    modes = [int(s.mode) for s in dataset.samples]
    n_speak = sum(1 for m in modes if m == 0)
    n_listen = sum(1 for m in modes if m == 1)
    if n_speak == 0 or n_listen == 0:
        return None
    w_speak = speaking_ratio / float(n_speak)
    w_listen = (1.0 - speaking_ratio) / float(n_listen)
    weights = [w_speak if m == 0 else w_listen for m in modes]
    return WeightedRandomSampler(weights=weights, num_samples=len(modes), replacement=True)


def build_student_config(cfg: dict[str, Any]) -> DyadicBrainConfig:
    m = cfg.get("model", {})
    return DyadicBrainConfig(
        n_mels=int(m.get("n_mels", 80)),
        emotion_dim=int(m.get("emotion_dim", 6)),
        mode_dim=int(m.get("mode_dim", 1)),
        conv_channels=int(m.get("conv_channels", 256)),
        conv_kernel_size=int(m.get("conv_kernel_size", 3)),
        conv_dilations=list(m.get("conv_dilations", [1, 2, 1])),
        hidden_dim=int(m.get("hidden_dim", 416)),
        gru_layers=int(m.get("gru_layers", 4)),
        head_dropout=float(m.get("head_dropout", 0.05)),
        lookahead_frames=int(m.get("lookahead_frames", 4)),
        neck_limits_rad=tuple(float(x) for x in m.get("neck_limits_rad", [0.55, 0.45, 0.35])),
        gaze_limits_deg=tuple(float(x) for x in m.get("gaze_limits_deg", [25.78, 20.05])),
    )


@torch.no_grad()
def _evaluate_student(
    model: torch.nn.Module,
    val_loader: DataLoader,
    loss_fn: DyadicCompositeLoss,
    device: torch.device,
    use_amp: bool,
    amp_dtype: torch.dtype,
    max_batches: int = 20,
) -> dict[str, float]:
    was_training = model.training
    model.eval()
    totals: dict[str, float] = {"total": 0.0, "l1_all": 0.0, "l1_lip": 0.0, "l_neck": 0.0, "l_listen": 0.0}
    n = 0
    for batch in val_loader:
        if n >= max_batches:
            break
        mel = batch["mel"].to(device, non_blocking=True)
        emo = batch["emotion"].to(device, non_blocking=True)
        mode = batch["mode"].to(device, non_blocking=True)
        tgt_bs = batch["blendshapes"].to(device, non_blocking=True)
        tgt_neck = batch["neck_pose"].to(device, non_blocking=True)
        tgt_gaze = batch["gaze_offset"].to(device, non_blocking=True)
        tgt_blink = batch["blink_micro"].to(device, non_blocking=True)
        mask = batch["valid_mask"].to(device, non_blocking=True)
        h0 = torch.zeros(model.cfg.total_state_layers, mel.shape[0], model.cfg.hidden_dim, device=device, dtype=mel.dtype)
        with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            p_bs, p_nk, p_gz, p_bl, _ = model(mel, emo, mode, h0)
            losses = loss_fn(p_bs, p_nk, p_gz, p_bl, tgt_bs, tgt_neck, tgt_gaze, tgt_blink, mode, mask)
        for k in totals:
            totals[k] += float(losses[k].item())
        n += 1
    if was_training:
        model.train()
    return {k: v / float(max(1, n)) for k, v in totals.items()}


def train_student(
    config_path: Path | str,
    shard_paths: list[Path | str],
    persistence_root: Path | str,
    *,
    model_hf_sync: HFHubSync | None = None,
    watchdog: CUBudgetWatchdog | None = None,
    webhook_url: str | None = None,
    run_name: str = "dyadic_student",
    max_steps_override: int | None = None,
    device_override: str | None = None,
    use_acoustic_shield: bool | None = None,
    lookahead_override: int | None = None,
) -> dict[str, Any]:
    """Train DyadicAvatarBrain with full disconnect-resumable checkpointing & real validation."""
    cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    tcfg = cfg["training"]
    lcfg = cfg["loss"]
    acfg = cfg.get("acoustic_shield", {})

    seed = int(cfg.get("seed", 42))
    set_seed(seed)

    device = torch.device(device_override or ("cuda" if torch.cuda.is_available() else "cpu"))
    use_amp, amp_dtype, use_scaler = resolve_amp_dtype(device, bool(tcfg.get("amp", True)))

    model_cfg = build_student_config(cfg)
    if lookahead_override is not None:
        model_cfg.lookahead_frames = int(lookahead_override)
    model = DyadicAvatarBrain(model_cfg).to(device)
    ema = ModelEMA(model, decay=float(tcfg.get("ema_decay", 0.999)))

    loss_fn = DyadicCompositeLoss(
        DyadicLossWeights(
            w_l1_all=float(lcfg.get("w_l1_all", 1.0)),
            w_lip_l1=float(lcfg.get("w_lip_l1", 2.5)),
            w_vel=float(lcfg.get("w_vel", 1.5)),
            w_acc=float(lcfg.get("w_acc", 0.75)),
            w_listen_mouth_open=float(lcfg.get("w_listen_mouth_open", 3.0)),
            w_neck=float(lcfg.get("w_neck", 1.2)),
            w_gaze=float(lcfg.get("w_gaze", 0.8)),
            w_blink=float(lcfg.get("w_blink", 0.5)),
        )
    ).to(device)

    shield_enabled = bool(acfg.get("enabled", True)) if use_acoustic_shield is None else use_acoustic_shield
    augmenter = AcousticShieldAugmenter(
        AcousticShieldConfig(
            enabled=shield_enabled,
            prob=float(acfg.get("prob", 0.85)),
            snr_db_range=tuple(float(x) for x in acfg.get("snr_db_range", [5.0, 25.0])),
            rir_prob=float(acfg.get("rir_prob", 0.55)),
            packet_loss_prob=float(acfg.get("packet_loss_prob", 0.40)),
            packet_loss_rate_range=tuple(float(x) for x in acfg.get("packet_loss_rate_range", [0.01, 0.05])),
            eq_gain_jitter_prob=float(acfg.get("eq_gain_jitter_prob", 0.70)),
            gain_db_range=tuple(float(x) for x in acfg.get("gain_db_range", [-9.0, 6.0])),
            opus_sim_prob=float(acfg.get("opus_sim_prob", 0.65)),
            opus_bitrate_kbps_range=tuple(int(x) for x in acfg.get("opus_bitrate_kbps_range", [12, 32])),
            use_ffmpeg_opus=bool(acfg.get("use_ffmpeg_opus", False)),
        )
    )

    train_samples, val_samples = split_samples_train_val(shard_paths, val_fraction=0.10)
    logger.info(
        "Dataset split for %s: train=%d (m0=%d, m1=%d) val=%d (m0=%d, m1=%d)",
        run_name,
        len(train_samples),
        sum(1 for s in train_samples if s.mode == 0),
        sum(1 for s in train_samples if s.mode == 1),
        len(val_samples),
        sum(1 for s in val_samples if s.mode == 0),
        sum(1 for s in val_samples if s.mode == 1),
    )

    seq_len = int(tcfg.get("seq_len_frames", 240))
    dataset = DyadicShardDataset(
        shard_paths,
        seq_len_frames=seq_len,
        lookahead_frames=model_cfg.lookahead_frames,
        augmenter=augmenter,
        seed=seed,
        samples_override=train_samples,
    )
    val_dataset = DyadicShardDataset(
        shard_paths,
        seq_len_frames=seq_len,
        lookahead_frames=model_cfg.lookahead_frames,
        augmenter=None,
        seed=seed + 1,
        samples_override=val_samples,
        eval_mode=True,
    )
    sampler = _build_balanced_sampler(dataset, float(tcfg.get("speaking_ratio", 0.65)))
    batch_size = max(1, min(int(tcfg.get("batch_size", 32)), len(dataset)))
    val_batch_size = max(1, min(int(tcfg.get("batch_size", 32)), len(val_dataset)))
    nw = 2 if (device.type == "cuda" and len(dataset) >= 64) else 0
    loader = DataLoader(
        dataset,
        batch_size=batch_size,
        sampler=sampler,
        shuffle=(sampler is None),
        num_workers=nw,
        pin_memory=(device.type == "cuda"),
        drop_last=False,
    )
    val_loader = DataLoader(
        val_dataset,
        batch_size=val_batch_size,
        shuffle=False,
        num_workers=0,
        pin_memory=(device.type == "cuda"),
    )

    max_lr = float(tcfg.get("lr", 3e-4))
    min_lr = float(tcfg.get("min_lr", 1e-5))
    warmup_steps = int(tcfg.get("warmup_steps", 1000))
    max_steps = int(max_steps_override if max_steps_override is not None else tcfg.get("max_steps", 60000))
    val_interval = int(tcfg.get("val_interval_steps", 1000))
    grad_clip = float(tcfg.get("grad_clip_norm", 1.0))

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=max_lr,
        weight_decay=float(tcfg.get("weight_decay", 0.01)),
    )
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer,
        lr_lambda=lambda s: _cosine_lr(s, warmup_steps, max_steps, max_lr, min_lr) / max_lr,
    )
    scaler = torch.amp.GradScaler("cuda", enabled=use_scaler)

    ckpt_sync = CheckpointSync(
        Path(persistence_root) / "checkpoints",
        run_name=run_name,
        interval_seconds=float(tcfg.get("checkpoint_interval_seconds", 600.0)),
        hf_sync=model_hf_sync,
    )

    global_step = 0
    epoch = 0
    best_val_metric = float("inf")

    resume = ckpt_sync.load_latest(map_location=str(device))
    if resume is not None:
        model.load_state_dict(resume["model"])
        ema.load_state_dict(resume["ema"])
        optimizer.load_state_dict(resume["optimizer"])
        scheduler.load_state_dict(resume["scheduler"])
        if use_scaler and "scaler" in resume:
            scaler.load_state_dict(resume["scaler"])
        global_step = int(resume.get("global_step", 0))
        epoch = int(resume.get("epoch", 0))
        best_val_metric = float(resume.get("best_val_metric", float("inf")))
        restore_rng_states(resume.get("rng_states"))
        logger.info("Resumed %s at step=%d epoch=%d best=%.5f", run_name, global_step, epoch, best_val_metric)

    def _build_ckpt_payload() -> dict[str, Any]:
        return {
            "model": model.state_dict(),
            "ema": ema.state_dict(),
            "optimizer": optimizer.state_dict(),
            "scheduler": scheduler.state_dict(),
            "scaler": scaler.state_dict(),
            "global_step": global_step,
            "epoch": epoch,
            "best_val_metric": best_val_metric,
            "model_config": model_cfg.__dict__,
        }

    if watchdog is not None:
        watchdog.on_before_stop = lambda _snap: ckpt_sync.save(_build_ckpt_payload(), sync_push=True)

    history: list[dict[str, float]] = []
    model.train()
    stopped_reason = "completed"

    while global_step < max_steps:
        for batch in loader:
            if global_step >= max_steps:
                break
            if watchdog and watchdog.check_and_handle().should_stop:
                stopped_reason = "watchdog_stopped"
                send_webhook(webhook_url, f"Training {run_name} paused at step {global_step}/{max_steps} by CU watchdog.")
                break

            mel = batch["mel"].to(device, non_blocking=True)
            emo = batch["emotion"].to(device, non_blocking=True)
            mode = batch["mode"].to(device, non_blocking=True)
            tgt_bs = batch["blendshapes"].to(device, non_blocking=True)
            tgt_neck = batch["neck_pose"].to(device, non_blocking=True)
            tgt_gaze = batch["gaze_offset"].to(device, non_blocking=True)
            tgt_blink = batch["blink_micro"].to(device, non_blocking=True)
            mask = batch["valid_mask"].to(device, non_blocking=True)

            h0 = model.init_hidden(batch_size=mel.shape[0], device=device, dtype=mel.dtype)
            optimizer.zero_grad(set_to_none=True)

            with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
                pred_bs, pred_neck, pred_gaze, pred_blink, _ = model(mel, emo, mode, h0)
                losses = loss_fn(
                    pred_bs,
                    pred_neck,
                    pred_gaze,
                    pred_blink,
                    tgt_bs,
                    tgt_neck,
                    tgt_gaze,
                    tgt_blink,
                    mode,
                    mask,
                )
                loss = losses["total"]

            if use_scaler:
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
                scaler.step(optimizer)
                scaler.update()
            else:
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
                optimizer.step()

            scheduler.step()
            ema.update(model)

            global_step += 1
            metric = float(loss.detach().item())
            history.append({"step": float(global_step), "loss": metric, "lip_l1": float(losses["l1_lip"].item())})

            if global_step % val_interval == 0 or global_step == max_steps:
                eval_model = ema.shadow if global_step >= min(200, max_steps) else model
                val_metrics = _evaluate_student(eval_model, val_loader, loss_fn, device, use_amp, amp_dtype)
                val_loss = val_metrics["total"]
                is_best = val_loss < best_val_metric
                if is_best:
                    best_val_metric = val_loss
                logger.info(
                    "[%s] step=%d/%d train=%.5f val=%.5f lip_l1=%.5f neck=%.5f listen_open=%.5f best=%.5f",
                    run_name, global_step, max_steps, metric, val_loss,
                    val_metrics["l1_lip"], val_metrics["l_neck"], val_metrics["l_listen"], best_val_metric,
                )
                if is_best:
                    ckpt_sync.save(_build_ckpt_payload(), is_best=True, sync_push=False)

            if ckpt_sync.should_save():
                ckpt_sync.save(_build_ckpt_payload(), is_best=False, sync_push=False)
                if watchdog:
                    watchdog.log_status()

        epoch += 1
        if stopped_reason != "completed":
            break

    # Final validation & save WITHOUT unconditionally overwriting checkpoint_best.pt
    val_final = _evaluate_student(ema.shadow, val_loader, loss_fn, device, use_amp, amp_dtype)
    final_is_best = (not ckpt_sync.best_path.exists()) or (val_final["total"] < best_val_metric)
    if final_is_best:
        best_val_metric = min(best_val_metric, val_final["total"])
    final_path = ckpt_sync.save(_build_ckpt_payload(), is_best=final_is_best, sync_push=True)
    ckpt_sync.flush()
    return {
        "status": stopped_reason,
        "run_name": run_name,
        "global_step": global_step,
        "epoch": epoch,
        "num_params": model.count_parameters(),
        "best_loss": best_val_metric,
        "final_val": val_final,
        "initial_loss": history[0]["loss"] if history else None,
        "final_loss": history[-1]["loss"] if history else None,
        "checkpoint_path": str(final_path),
        "best_checkpoint_path": str(ckpt_sync.best_path if ckpt_sync.best_path.exists() else final_path),
        "history": history,
    }
