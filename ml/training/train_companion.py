"""Resumable trainer for Tiny User-Emotion + VAD + End-of-Turn / Backchannel predictor."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader
import yaml

from ml.colab.sync import CheckpointSync, HFHubSync
from ml.colab.watchdog import CUBudgetWatchdog
from ml.models.companion_eot import CompanionEoTConfig, TinyUserEmotionEoT
from ml.training.augment import AcousticShieldAugmenter, AcousticShieldConfig
from ml.training.dataset import DyadicShardDataset, split_samples_train_val
from ml.training.trainer import resolve_amp_dtype, set_seed

logger = logging.getLogger(__name__)


def build_companion_config(cfg: dict[str, Any]) -> CompanionEoTConfig:
    c = cfg.get("companion", {})
    return CompanionEoTConfig(
        n_mels=int(c.get("n_mels", 80)),
        conv_channels=int(c.get("conv_channels", 96)),
        hidden_dim=int(c.get("hidden_dim", 128)),
        gru_layers=int(c.get("gru_layers", 2)),
        emotion_classes=int(c.get("emotion_classes", 6)),
        dropout=float(c.get("dropout", 0.10)),
    )


def _companion_loss(
    model: TinyUserEmotionEoT,
    batch: dict[str, torch.Tensor],
    device: torch.device,
    use_amp: bool,
    amp_dtype: torch.dtype,
) -> tuple[torch.Tensor, dict[str, float]]:
    mel = batch["mel"].to(device, non_blocking=True)
    emo_tgt = batch["emotion"].to(device, non_blocking=True)
    vad_tgt = batch["vad"].to(device, non_blocking=True).unsqueeze(-1)
    eot_tgt = batch["eot"].to(device, non_blocking=True).unsqueeze(-1)
    bc_tgt = batch["backchannel"].to(device, non_blocking=True).unsqueeze(-1)
    mask = batch["valid_mask"].to(device, non_blocking=True).unsqueeze(-1)
    denom = mask.sum().clamp_min(1.0)

    h0 = model.init_hidden(batch_size=mel.shape[0], device=device, dtype=mel.dtype)
    with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
        emo_p, vad_p, eot_p, bc_p, _ = model(mel, h0)
    # Compute BCE/NLL outside autocast in FP32 to satisfy PyTorch AMP safety checks.
    with torch.amp.autocast(device_type=device.type, enabled=False):
        emo_tgt_seq = emo_tgt.float().unsqueeze(1).expand_as(emo_p)
        loss_emo = (-(emo_tgt_seq * torch.log(emo_p.float().clamp_min(1e-7))).sum(dim=-1, keepdim=True) * mask.float()).sum() / denom.float()
        loss_vad = (F.binary_cross_entropy(vad_p.float().clamp(1e-6, 1.0 - 1e-6), vad_tgt.float(), reduction="none") * mask.float()).sum() / denom.float()
        loss_eot = (F.binary_cross_entropy(eot_p.float().clamp(1e-6, 1.0 - 1e-6), eot_tgt.float(), reduction="none") * mask.float()).sum() / denom.float()
        loss_bc = (F.binary_cross_entropy(bc_p.float().clamp(1e-6, 1.0 - 1e-6), bc_tgt.float(), reduction="none") * mask.float()).sum() / denom.float()
        loss = loss_emo + 1.5 * loss_vad + 1.5 * loss_eot + 1.0 * loss_bc
    return loss, {
        "total": float(loss.detach().item()),
        "emo": float(loss_emo.detach().item()),
        "vad": float(loss_vad.detach().item()),
        "eot": float(loss_eot.detach().item()),
        "bc": float(loss_bc.detach().item()),
    }


@torch.no_grad()
def _eval_companion(
    model: TinyUserEmotionEoT,
    val_loader: DataLoader,
    device: torch.device,
    use_amp: bool,
    amp_dtype: torch.dtype,
    max_batches: int = 20,
) -> dict[str, float]:
    model.eval()
    acc = {"total": 0.0, "emo": 0.0, "vad": 0.0, "eot": 0.0, "bc": 0.0}
    n = 0
    for batch in val_loader:
        if n >= max_batches:
            break
        _, m = _companion_loss(model, batch, device, use_amp, amp_dtype)
        for k in acc:
            acc[k] += m[k]
        n += 1
    model.train()
    return {k: v / float(max(1, n)) for k, v in acc.items()}


def train_companion(
    config_path: Path | str,
    shard_paths: list[Path | str],
    persistence_root: Path | str,
    *,
    model_hf_sync: HFHubSync | None = None,
    watchdog: CUBudgetWatchdog | None = None,
    max_steps_override: int | None = None,
    device_override: str | None = None,
) -> dict[str, Any]:
    cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    ccfg = cfg["companion"]
    seed = int(cfg.get("seed", 42))
    set_seed(seed)

    device = torch.device(device_override or ("cuda" if torch.cuda.is_available() else "cpu"))
    use_amp, amp_dtype, use_scaler = resolve_amp_dtype(device, True)
    model_cfg = build_companion_config(cfg)
    model = TinyUserEmotionEoT(model_cfg).to(device)

    train_samples, val_samples = split_samples_train_val(shard_paths, val_fraction=0.10)
    augmenter = AcousticShieldAugmenter(AcousticShieldConfig(enabled=True, prob=0.90))
    seq_len = int(ccfg.get("seq_len_frames", 240))
    dataset = DyadicShardDataset(
        shard_paths,
        seq_len_frames=seq_len,
        lookahead_frames=0,
        augmenter=augmenter,
        seed=seed,
        samples_override=train_samples,
    )
    val_dataset = DyadicShardDataset(
        shard_paths,
        seq_len_frames=seq_len,
        lookahead_frames=0,
        augmenter=None,
        seed=seed + 1,
        samples_override=val_samples,
        eval_mode=True,
    )
    bs = max(1, min(int(ccfg.get("batch_size", 64)), len(dataset)))
    vbs = max(1, min(int(ccfg.get("batch_size", 64)), len(val_dataset)))
    nw = 2 if (device.type == "cuda" and len(dataset) >= 64) else 0
    loader = DataLoader(dataset, batch_size=bs, shuffle=True, num_workers=nw, pin_memory=(device.type == "cuda"))
    val_loader = DataLoader(val_dataset, batch_size=vbs, shuffle=False, num_workers=0, pin_memory=(device.type == "cuda"))

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=float(ccfg.get("lr", 5e-4)),
        weight_decay=float(ccfg.get("weight_decay", 0.01)),
    )
    scaler = torch.amp.GradScaler("cuda", enabled=use_scaler)
    ckpt_sync = CheckpointSync(
        Path(persistence_root) / "checkpoints",
        run_name="companion_eot",
        interval_seconds=600.0,
        hf_sync=model_hf_sync,
    )

    max_steps = int(max_steps_override if max_steps_override is not None else ccfg.get("max_steps", 25000))
    val_interval = min(1000, max(1, max_steps // 10))
    global_step = 0
    best_loss = float("inf")
    last_loss = 0.0

    resume = ckpt_sync.load_latest(map_location=str(device))
    if resume is not None:
        model.load_state_dict(resume["model"])
        optimizer.load_state_dict(resume["optimizer"])
        global_step = int(resume.get("global_step", 0))
        best_loss = float(resume.get("best_val_metric", float("inf")))

    model.train()
    while global_step < max_steps:
        for batch in loader:
            if global_step >= max_steps:
                break
            if watchdog and watchdog.check_and_handle().should_stop:
                break
            optimizer.zero_grad(set_to_none=True)
            loss, m = _companion_loss(model, batch, device, use_amp, amp_dtype)
            if use_scaler:
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), float(ccfg.get("grad_clip_norm", 1.0)))
                scaler.step(optimizer)
                scaler.update()
            else:
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), float(ccfg.get("grad_clip_norm", 1.0)))
                optimizer.step()
            global_step += 1
            last_loss = m["total"]

            if global_step % val_interval == 0 or global_step == max_steps:
                vm = _eval_companion(model, val_loader, device, use_amp, amp_dtype)
                is_best = vm["total"] < best_loss
                if is_best:
                    best_loss = vm["total"]
                logger.info(
                    "[companion] step=%d/%d train=%.4f val=%.4f emo=%.4f vad=%.4f eot=%.4f bc=%.4f best=%.4f",
                    global_step, max_steps, last_loss, vm["total"], vm["emo"], vm["vad"], vm["eot"], vm["bc"], best_loss,
                )
                if is_best:
                    ckpt_sync.save(
                        {
                            "model": model.state_dict(),
                            "optimizer": optimizer.state_dict(),
                            "global_step": global_step,
                            "best_val_metric": best_loss,
                            "model_config": model_cfg.__dict__,
                        },
                        is_best=True,
                        sync_push=False,
                    )
            if ckpt_sync.should_save():
                ckpt_sync.save(
                    {
                        "model": model.state_dict(),
                        "optimizer": optimizer.state_dict(),
                        "global_step": global_step,
                        "best_val_metric": best_loss,
                        "model_config": model_cfg.__dict__,
                    },
                    is_best=False,
                    sync_push=False,
                )

    vm_final = _eval_companion(model, val_loader, device, use_amp, amp_dtype)
    final_is_best = (not ckpt_sync.best_path.exists()) or (vm_final["total"] < best_loss)
    if final_is_best:
        best_loss = min(best_loss, vm_final["total"])
    ckpt_path = ckpt_sync.save(
        {
            "model": model.state_dict(),
            "optimizer": optimizer.state_dict(),
            "global_step": global_step,
            "best_val_metric": best_loss,
            "model_config": model_cfg.__dict__,
        },
        is_best=final_is_best,
        sync_push=True,
    )
    ckpt_sync.flush()
    return {
        "status": "ok",
        "global_step": global_step,
        "num_params": model.count_parameters(),
        "final_loss": last_loss,
        "final_val": vm_final,
        "best_loss": best_loss,
        "checkpoint_path": str(ckpt_sync.best_path if ckpt_sync.best_path.exists() else ckpt_path),
    }
