"""Causal Streaming Unified Dyadic Avatar Brain (Depthwise-Separable Conv + FiLM + 4-layer Stateful GRU).

Every single op lowers cleanly to standard onnxruntime-web WebGPU & WASM ops (zero custom ops).
Exact causal conv caches are packed into extra rows of `hidden_in [L, 1, H]` so the public
ONNX signature matches `RIG_CONTRACT.md` exactly while guaranteeing strict streaming == batch parity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import torch
import torch.nn as nn
import torch.nn.functional as F


@dataclass
class DyadicBrainConfig:
    n_mels: int = 80
    emotion_dim: int = 6
    mode_dim: int = 1
    conv_channels: int = 256
    conv_kernel_size: int = 3
    conv_dilations: list[int] = field(default_factory=lambda: [1, 2, 1])
    hidden_dim: int = 416
    gru_layers: int = 4
    head_dropout: float = 0.05
    lookahead_frames: int = 4  # 66.7 ms at 60 FPS (external audio lookahead alignment)
    neck_limits_rad: tuple[float, float, float] = (0.55, 0.45, 0.35)
    gaze_limits_deg: tuple[float, float] = (25.78, 20.05)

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


class CausalDSConvFiLMBlock(nn.Module):
    """Strictly causal depthwise-separable Conv1d block with explicit cache input/output + FiLM."""

    def __init__(self, channels: int, kernel_size: int, dilation: int) -> None:
        super().__init__()
        self.channels = channels
        self.kernel_size = kernel_size
        self.dilation = dilation
        self.pad = (kernel_size - 1) * dilation

        self.dw_conv = nn.Conv1d(
            channels,
            channels,
            kernel_size=kernel_size,
            dilation=dilation,
            groups=channels,
            padding=0,  # explicit cache concatenation gives exact streaming parity
        )
        self.pw_conv = nn.Conv1d(channels, channels, kernel_size=1)
        self.norm = nn.LayerNorm(channels)

    def forward(
        self,
        x: torch.Tensor,          # [B, C, T]
        cache_in: torch.Tensor,   # [B, C, pad]
        gamma: torch.Tensor,      # [B, C, 1]
        beta: torch.Tensor,       # [B, C, 1]
    ) -> tuple[torch.Tensor, torch.Tensor]:
        padded = torch.cat([cache_in, x], dim=-1)  # [B, C, pad + T]
        cache_out = padded[:, :, -self.pad :]      # [B, C, pad]

        h = self.dw_conv(padded)                   # [B, C, T]
        h = self.pw_conv(h)
        h = self.norm(h.transpose(1, 2)).transpose(1, 2)
        h = h * (1.0 + gamma) + beta
        h = F.silu(h)
        return x + h, cache_out


class DyadicAvatarBrain(nn.Module):
    """Unified Speaking (m=0) + Active Listening (m=1) causal streaming avatar model."""

    def __init__(self, cfg: DyadicBrainConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or DyadicBrainConfig()
        c = self.cfg.conv_channels
        h = self.cfg.hidden_dim
        cond_in = self.cfg.emotion_dim + self.cfg.mode_dim

        self.input_proj = nn.Sequential(
            nn.Linear(self.cfg.n_mels, c),
            nn.LayerNorm(c),
            nn.SiLU(),
        )

        # Shared conditioning encoder -> FiLM parameters for every conv block + GRU output
        self.cond_mlp = nn.Sequential(
            nn.Linear(cond_in, 128),
            nn.SiLU(),
            nn.Linear(128, 128),
            nn.SiLU(),
        )
        self.conv_film = nn.ModuleList(
            [nn.Linear(128, c * 2) for _ in self.cfg.conv_dilations]
        )
        self.gru_film = nn.Linear(128, h * 2)

        self.conv_blocks = nn.ModuleList(
            [
                CausalDSConvFiLMBlock(c, self.cfg.conv_kernel_size, d)
                for d in self.cfg.conv_dilations
            ]
        )

        self.to_gru = nn.Linear(c, h)
        self.gru = nn.GRU(
            input_size=h,
            hidden_size=h,
            num_layers=self.cfg.gru_layers,
            batch_first=True,
            dropout=0.0,
        )
        self.post_norm = nn.LayerNorm(h)
        self.drop = nn.Dropout(self.cfg.head_dropout)

        # Multi-head output projections (59 dims total matching RIG_CONTRACT.md)
        self.head_blendshapes = nn.Sequential(
            nn.Linear(h, h // 2),
            nn.SiLU(),
            nn.Linear(h // 2, 52),
        )
        self.head_neck = nn.Sequential(
            nn.Linear(h, 128),
            nn.SiLU(),
            nn.Linear(128, 3),
        )
        self.head_gaze = nn.Sequential(
            nn.Linear(h, 128),
            nn.SiLU(),
            nn.Linear(128, 2),
        )
        self.head_blink = nn.Sequential(
            nn.Linear(h, 64),
            nn.SiLU(),
            nn.Linear(64, 2),
        )

        self.register_buffer(
            "neck_limits",
            torch.tensor(self.cfg.neck_limits_rad, dtype=torch.float32),
            persistent=False,
        )
        self.register_buffer(
            "gaze_limits",
            torch.tensor(self.cfg.gaze_limits_deg, dtype=torch.float32),
            persistent=False,
        )

    def init_hidden(self, batch_size: int = 1, device: torch.device | str = "cpu", dtype: torch.dtype = torch.float32) -> torch.Tensor:
        return torch.zeros(
            self.cfg.total_state_layers,
            batch_size,
            self.cfg.hidden_dim,
            device=device,
            dtype=dtype,
        )

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def forward(
        self,
        mel_chunk: torch.Tensor,   # [B, T, 80]
        emotion: torch.Tensor,     # [B, 6]
        mode: torch.Tensor,        # [B, 1]
        hidden_in: torch.Tensor,   # [L, B, H]
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        b = mel_chunk.shape[0]
        c = self.cfg.conv_channels
        h_dim = self.cfg.hidden_dim
        l_gru = self.cfg.gru_layers
        conv_elems = self.cfg.conv_state_elements
        conv_rows = self.cfg.conv_state_rows

        # Unpack GRU hidden states and exact causal conv ring cache from hidden_in
        gru_h_in = hidden_in[:l_gru, :, :].contiguous()
        conv_state_flat = hidden_in[l_gru:, :, :].transpose(0, 1).reshape(b, conv_rows * h_dim)

        # Conditioning embedding
        cond = self.cond_mlp(torch.cat([emotion, mode], dim=-1))  # [B, 128]

        # Input projection -> [B, C, T]
        x = self.input_proj(mel_chunk).transpose(1, 2)

        new_caches: list[torch.Tensor] = []
        offset = 0
        for idx, block in enumerate(self.conv_blocks):
            size = block.pad * c
            cache_i = conv_state_flat[:, offset : offset + size].reshape(b, c, block.pad)
            offset += size
            gb = self.conv_film[idx](cond)
            gamma, beta = gb[:, :c].unsqueeze(-1), gb[:, c:].unsqueeze(-1)
            x, cache_out = block(x, cache_i, gamma, beta)
            new_caches.append(cache_out.reshape(b, size))

        # Repack conv caches into [conv_rows, B, H]
        packed_conv = torch.cat(new_caches, dim=-1)  # [B, conv_elems]
        pad_tail = conv_rows * h_dim - conv_elems
        if pad_tail > 0:
            zeros = torch.zeros(b, pad_tail, device=packed_conv.device, dtype=packed_conv.dtype)
            packed_conv = torch.cat([packed_conv, zeros], dim=-1)
        conv_h_out = packed_conv.reshape(b, conv_rows, h_dim).transpose(0, 1)  # [conv_rows, B, H]

        # 4-layer stateful GRU core
        seq = self.to_gru(x.transpose(1, 2))  # [B, T, H]
        gru_out, gru_h_out = self.gru(seq, gru_h_in)
        gru_out = self.post_norm(gru_out)

        gb_gru = self.gru_film(cond)
        g_gamma = gb_gru[:, :h_dim].unsqueeze(1)
        g_beta = gb_gru[:, h_dim:].unsqueeze(1)
        feat = self.drop(gru_out * (1.0 + g_gamma) + g_beta)

        # Multi-head bounded outputs (safe under silence, clipping, and pure noise)
        blendshapes = torch.sigmoid(self.head_blendshapes(feat))
        neck_pose = torch.tanh(self.head_neck(feat)) * self.neck_limits.view(1, 1, 3)
        gaze_offset = torch.tanh(self.head_gaze(feat)) * self.gaze_limits.view(1, 1, 2)
        blink_micro = torch.sigmoid(self.head_blink(feat))

        hidden_out = torch.cat([gru_h_out, conv_h_out], dim=0)
        return blendshapes, neck_pose, gaze_offset, blink_micro, hidden_out
