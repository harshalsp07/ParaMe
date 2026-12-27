"""Tiny User-Emotion + VAD + End-of-Turn / Backchannel Predictor (< 3 MB quantized ONNX)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import torch
import torch.nn as nn
import torch.nn.functional as F


@dataclass
class CompanionEoTConfig:
    n_mels: int = 80
    conv_channels: int = 96
    conv_kernel_size: int = 3
    conv_dilations: list[int] = field(default_factory=lambda: [1, 2])
    hidden_dim: int = 128
    gru_layers: int = 2
    emotion_classes: int = 6
    dropout: float = 0.10

    @property
    def conv_cache_frames(self) -> list[int]:
        return [(self.conv_kernel_size - 1) * d for d in self.conv_dilations]

    @property
    def conv_state_elements(self) -> int:
        return sum(self.conv_cache_frames) * self.conv_channels

    @property
    def conv_state_rows(self) -> int:
        return math.ceil(self.conv_state_elements / self.hidden_dim)

    @property
    def total_state_layers(self) -> int:
        return self.gru_layers + self.conv_state_rows


class _CausalBlock(nn.Module):
    def __init__(self, channels: int, kernel_size: int, dilation: int) -> None:
        super().__init__()
        self.pad = (kernel_size - 1) * dilation
        self.dw = nn.Conv1d(channels, channels, kernel_size=kernel_size, dilation=dilation, groups=channels, padding=0)
        self.pw = nn.Conv1d(channels, channels, kernel_size=1)
        self.norm = nn.LayerNorm(channels)

    def forward(self, x: torch.Tensor, cache_in: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        padded = torch.cat([cache_in, x], dim=-1)
        cache_out = padded[:, :, -self.pad :]
        h = self.pw(self.dw(padded))
        h = self.norm(h.transpose(1, 2)).transpose(1, 2)
        return x + F.silu(h), cache_out


class TinyUserEmotionEoT(nn.Module):
    """Causal streaming companion model operating on noisy local visitor mic audio."""

    def __init__(self, cfg: CompanionEoTConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or CompanionEoTConfig()
        c = self.cfg.conv_channels
        h = self.cfg.hidden_dim

        self.in_proj = nn.Sequential(nn.Linear(self.cfg.n_mels, c), nn.LayerNorm(c), nn.SiLU())
        self.blocks = nn.ModuleList(
            [_CausalBlock(c, self.cfg.conv_kernel_size, d) for d in self.cfg.conv_dilations]
        )
        self.to_gru = nn.Linear(c, h)
        self.gru = nn.GRU(h, h, num_layers=self.cfg.gru_layers, batch_first=True)
        self.norm = nn.LayerNorm(h)
        self.drop = nn.Dropout(self.cfg.dropout)

        self.head_emotion = nn.Linear(h, self.cfg.emotion_classes)
        self.head_vad = nn.Linear(h, 1)
        self.head_eot = nn.Linear(h, 1)
        self.head_backchannel = nn.Linear(h, 1)

    def init_hidden(self, batch_size: int = 1, device: torch.device | str = "cpu", dtype: torch.dtype = torch.float32) -> torch.Tensor:
        return torch.zeros(self.cfg.total_state_layers, batch_size, self.cfg.hidden_dim, device=device, dtype=dtype)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def forward(
        self,
        mel_chunk: torch.Tensor,  # [B, T, 80]
        hidden_in: torch.Tensor,  # [L_c, B, H_c]
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        b = mel_chunk.shape[0]
        c = self.cfg.conv_channels
        h_dim = self.cfg.hidden_dim
        l_gru = self.cfg.gru_layers
        conv_elems = self.cfg.conv_state_elements
        conv_rows = self.cfg.conv_state_rows

        gru_h_in = hidden_in[:l_gru, :, :].contiguous()
        conv_flat = hidden_in[l_gru:, :, :].transpose(0, 1).reshape(b, conv_rows * h_dim)

        x = self.in_proj(mel_chunk).transpose(1, 2)
        caches: list[torch.Tensor] = []
        offset = 0
        for blk in self.blocks:
            size = blk.pad * c
            ci = conv_flat[:, offset : offset + size].reshape(b, c, blk.pad)
            offset += size
            x, co = blk(x, ci)
            caches.append(co.reshape(b, size))

        packed = torch.cat(caches, dim=-1)
        tail = conv_rows * h_dim - conv_elems
        if tail > 0:
            packed = torch.cat([packed, torch.zeros(b, tail, device=packed.device, dtype=packed.dtype)], dim=-1)
        conv_h_out = packed.reshape(b, conv_rows, h_dim).transpose(0, 1)

        seq = self.to_gru(x.transpose(1, 2))
        out, gru_h_out = self.gru(seq, gru_h_in)
        feat = self.drop(self.norm(out))

        emotion_probs = torch.softmax(self.head_emotion(feat), dim=-1)
        vad_prob = torch.sigmoid(self.head_vad(feat))
        eot_prob = torch.sigmoid(self.head_eot(feat))
        backchannel_prob = torch.sigmoid(self.head_backchannel(feat))
        hidden_out = torch.cat([gru_h_out, conv_h_out], dim=0)
        return emotion_probs, vad_prob, eot_prob, backchannel_prob, hidden_out
