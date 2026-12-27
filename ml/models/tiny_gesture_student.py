"""Compact causal co-speech gesture student (<3 MB INT8 ONNX target).

Distilled from PantoMatrix/EMAGE teacher predictions onto already-extracted
`expresso` + `indian_en_nptel` audio shards (~40 bonus Colab CUs). Runs inside
`dyadic.worker.ts` alongside `DyadicAvatarBrain` to animate LHM++ full-body
arm/hand/torso joints at 60 FPS for $0 Modal GPU cost per voice call.
"""

from __future__ import annotations

try:
    import torch
    import torch.nn as nn
except ImportError:  # pragma: no cover - optional outside ml/.venv
    torch = None  # type: ignore[assignment]
    nn = None  # type: ignore[assignment]

UPPER_BODY_JOINTS = 21  # spine, shoulders, elbows, wrists, neck, simplified hands
ROT_6D_CHANNELS = 6
OUTPUT_GESTURE_DIM = UPPER_BODY_JOINTS * ROT_6D_CHANNELS  # 126 continuous 6D rotation dims


if nn is not None:

    class TinyGestureStudent(nn.Module):
        """Lightweight causal Conv1d + GRU student converting 80-bin log-Mel to 6D upper-body rotations."""

        def __init__(
            self,
            n_mels: int = 80,
            hidden_dim: int = 192,
            out_dim: int = OUTPUT_GESTURE_DIM,
            num_layers: int = 2,
        ) -> None:
            super().__init__()
            self.n_mels = n_mels
            self.hidden_dim = hidden_dim
            self.out_dim = out_dim
            self.stem = nn.Sequential(
                nn.Conv1d(n_mels, hidden_dim, kernel_size=3, padding=0),
                nn.GELU(),
                nn.Conv1d(hidden_dim, hidden_dim, kernel_size=3, padding=0),
                nn.GELU(),
            )
            self.gru = nn.GRU(
                input_size=hidden_dim,
                hidden_size=hidden_dim,
                num_layers=num_layers,
                batch_first=True,
            )
            self.head = nn.Linear(hidden_dim, out_dim)

        def forward(self, mel: "torch.Tensor", h0: "torch.Tensor | None" = None):
            # Left-only causal padding (kernel=3 twice -> 4 frames total left pad).
            x = mel.transpose(1, 2)  # (B, n_mels, T)
            x = torch.nn.functional.pad(x, (4, 0))
            x = self.stem(x).transpose(1, 2)  # (B, T, H)
            y, hn = self.gru(x, h0)
            return self.head(y), hn

        def param_count(self) -> int:
            return sum(p.numel() for p in self.parameters())
