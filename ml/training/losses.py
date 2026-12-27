"""Composite dyadic avatar loss implementing lip precision, velocity/acc smoothness & listening closure."""

from __future__ import annotations

from dataclasses import dataclass

import torch
import torch.nn as nn

from ml.data_factory.contracts import load_rig_schema


@dataclass
class DyadicLossWeights:
    w_l1_all: float = 1.0
    w_lip_l1: float = 2.5
    w_vel: float = 1.5
    w_acc: float = 0.75
    w_listen_mouth_open: float = 3.0
    w_neck: float = 1.2
    w_gaze: float = 0.8
    w_blink: float = 0.5


def _masked_mean(tensor: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    while mask.ndim < tensor.ndim:
        mask = mask.unsqueeze(-1)
    denom = (mask.sum() * (tensor.numel() / max(mask.numel(), 1))).clamp_min(1e-6)
    return (tensor * mask).sum() / denom


class DyadicCompositeLoss(nn.Module):
    """Exact composite objective from the brief with validity masking.

    L = L1(y_hat, y) + w_lip * L1(mouth) + w_vel * ||d y_hat - d y||^2
        + w_acc * ||d2 y_hat - d2 y||^2 + w_listen * 1[m=1] * ||mouth_open_hat||^2
        + weighted neck/gaze/blink regression terms.
    """

    def __init__(self, weights: DyadicLossWeights | None = None) -> None:
        super().__init__()
        self.w = weights or DyadicLossWeights()
        schema = load_rig_schema()
        self.register_buffer("mouth_idx", torch.tensor(schema["mouth_indices"], dtype=torch.long), persistent=False)
        self.register_buffer("mouth_open_idx", torch.tensor(schema["mouth_open_indices"], dtype=torch.long), persistent=False)

    def forward(
        self,
        pred_bs: torch.Tensor,         # [B, T, 52]
        pred_neck: torch.Tensor,       # [B, T, 3]
        pred_gaze: torch.Tensor,       # [B, T, 2]
        pred_blink: torch.Tensor,      # [B, T, 2]
        tgt_bs: torch.Tensor,          # [B, T, 52]
        tgt_neck: torch.Tensor,        # [B, T, 3]
        tgt_gaze: torch.Tensor,        # [B, T, 2]
        tgt_blink: torch.Tensor,       # [B, T, 2]
        mode: torch.Tensor,            # [B, 1] (0=speak, 1=listen)
        valid_mask: torch.Tensor,      # [B, T]
    ) -> dict[str, torch.Tensor]:
        l1_all = _masked_mean((pred_bs - tgt_bs).abs(), valid_mask)
        l1_lip = _masked_mean(
            (pred_bs.index_select(-1, self.mouth_idx) - tgt_bs.index_select(-1, self.mouth_idx)).abs(),
            valid_mask,
        )

        # Normalize neck/gaze slightly so radians/degrees balance with [0,1] blendshapes
        l_neck = _masked_mean((pred_neck - tgt_neck).abs(), valid_mask) * 2.0
        l_gaze = _masked_mean((pred_gaze - tgt_gaze).abs() / 20.0, valid_mask)
        l_blink = _masked_mean((pred_blink - tgt_blink).abs(), valid_mask)

        # Pack 59-dim trajectory (with gaze scaled to [0,1] scale) for velocity & acceleration jitter loss
        y_hat = torch.cat([pred_bs, pred_neck, pred_gaze / 20.0, pred_blink], dim=-1)
        y_tgt = torch.cat([tgt_bs, tgt_neck, tgt_gaze / 20.0, tgt_blink], dim=-1)

        if y_hat.shape[1] >= 2:
            vel_mask = valid_mask[:, 1:] * valid_mask[:, :-1]
            vel_diff = (y_hat[:, 1:] - y_hat[:, :-1]) - (y_tgt[:, 1:] - y_tgt[:, :-1])
            l_vel = _masked_mean(vel_diff.pow(2), vel_mask)
        else:
            l_vel = pred_bs.new_zeros(())

        if y_hat.shape[1] >= 3:
            acc_mask = valid_mask[:, 2:] * valid_mask[:, 1:-1] * valid_mask[:, :-2]
            acc_hat = y_hat[:, 2:] - 2.0 * y_hat[:, 1:-1] + y_hat[:, :-2]
            acc_tgt = y_tgt[:, 2:] - 2.0 * y_tgt[:, 1:-1] + y_tgt[:, :-2]
            l_acc = _masked_mean((acc_hat - acc_tgt).pow(2), acc_mask)
        else:
            l_acc = pred_bs.new_zeros(())

        # Enforce smooth mouth closure during Listening (m = 1)
        listen_mask = valid_mask * (mode > 0.5).float()
        mouth_open_hat = pred_bs.index_select(-1, self.mouth_open_idx)
        if float(listen_mask.sum().detach().item()) > 0.0:
            l_listen = _masked_mean(mouth_open_hat.pow(2), listen_mask)
        else:
            l_listen = pred_bs.new_zeros(())

        total = (
            self.w.w_l1_all * l1_all
            + self.w.w_lip_l1 * l1_lip
            + self.w.w_neck * l_neck
            + self.w.w_gaze * l_gaze
            + self.w.w_blink * l_blink
            + self.w.w_vel * l_vel
            + self.w.w_acc * l_acc
            + self.w.w_listen_mouth_open * l_listen
        )
        return {
            "total": total,
            "l1_all": l1_all.detach(),
            "l1_lip": l1_lip.detach(),
            "l_neck": l_neck.detach(),
            "l_gaze": l_gaze.detach(),
            "l_blink": l_blink.detach(),
            "l_vel": l_vel.detach(),
            "l_acc": l_acc.detach(),
            "l_listen": l_listen.detach(),
        }
