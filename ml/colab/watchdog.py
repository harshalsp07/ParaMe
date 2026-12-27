"""Colab GPU detection and Compute Unit (CU) budget watchdog."""

from __future__ import annotations

import logging
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_CONFIG = Path("ml/configs/cu_budget.yaml")


def classify_gpu_name(raw_name: str | None) -> str:
    if not raw_name:
        return "CPU"
    name = raw_name.upper()
    if "H100" in name:
        return "H100"
    if "A100" in name:
        if "80GB" in name or "80G" in name:
            return "A100-80GB"
        return "A100-40GB"
    if "L4" in name:
        return "L4"
    if "V100" in name:
        return "V100"
    if "T4" in name:
        return "T4"
    return "UNKNOWN"


def detect_gpu_type() -> tuple[str, str]:
    """Return (canonical_gpu_tier, human_readable_device_name)."""
    try:
        import torch

        if not torch.cuda.is_available():
            return "CPU", "CPU"
        props = torch.cuda.get_device_properties(0)
        name = str(props.name)
        vram_gb = props.total_memory / (1024**3)
        if "A100" in name.upper() and vram_gb >= 60.0:
            return "A100-80GB", f"{name} ({vram_gb:.1f} GB)"
        return classify_gpu_name(name), f"{name} ({vram_gb:.1f} GB)"
    except Exception:
        return "CPU", "CPU"


@dataclass
class CUBudgetSnapshot:
    phase: str
    gpu_tier: str
    gpu_name: str
    elapsed_s: float
    cu_rate_per_hr: float
    estimated_cus: float
    phase_cap_cus: float
    safety_margin_cus: float
    remaining_cus: float
    should_stop: bool
    reason: str = ""


class CUBudgetWatchdog:
    """Tracks elapsed wall-clock time & estimated Colab CUs, triggering clean stop before cap."""

    def __init__(
        self,
        phase: str,
        *,
        config_path: Path | str = DEFAULT_BUDGET_CONFIG,
        prior_cus_used: float = 0.0,
        gpu_tier_override: str | None = None,
        on_before_stop: Callable[[CUBudgetSnapshot], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cfg = self._load_config(config_path)
        self.phase = phase
        self.prior_cus_used = float(prior_cus_used)
        self.on_before_stop = on_before_stop
        self._clock = clock
        self._start_t = clock()
        self._signal_stop = False
        self._stop_triggered = False

        if gpu_tier_override:
            self.gpu_tier, self.gpu_name = gpu_tier_override, gpu_tier_override
        else:
            self.gpu_tier, self.gpu_name = detect_gpu_type()

        rates: dict[str, Any] = cfg.get("gpu_cu_per_hour", {})
        self.cu_rate_per_hr = float(rates.get(self.gpu_tier, rates.get("UNKNOWN", 11.5)))

        phase_caps: dict[str, Any] = cfg.get("phase_caps_cus", {})
        self.phase_cap_cus = float(phase_caps.get(phase, cfg.get("total_budget_cus", 200.0)))
        self.safety_margin_cus = float(cfg.get("safety_margin_cus", 1.5))
        if self.phase_cap_cus <= self.safety_margin_cus:
            # Tiny caps (e.g., smoke test) still allow execution up to the exact cap.
            self.safety_margin_cus = 0.0

    @staticmethod
    def _load_config(config_path: Path | str) -> dict[str, Any]:
        p = Path(config_path)
        if not p.exists():
            return {}
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}

    def install_signal_handlers(self) -> None:
        def _handler(signum: int, _frame: Any) -> None:
            logger.warning("Received signal %d — requesting graceful checkpoint & exit", signum)
            self._signal_stop = True

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handler)
            except Exception:
                pass

    def snapshot(self) -> CUBudgetSnapshot:
        elapsed_s = max(0.0, self._clock() - self._start_t)
        estimated = self.prior_cus_used + (elapsed_s / 3600.0) * self.cu_rate_per_hr
        effective_cap = max(0.0, self.phase_cap_cus - self.safety_margin_cus)
        remaining = max(0.0, self.phase_cap_cus - estimated)

        should_stop = False
        reason = ""
        if self._signal_stop:
            should_stop = True
            reason = "signal_interrupt"
        elif self.cu_rate_per_hr > 0.0 and estimated >= effective_cap:
            should_stop = True
            reason = f"cu_cap_reached ({estimated:.2f} >= {effective_cap:.2f} CUs)"

        return CUBudgetSnapshot(
            phase=self.phase,
            gpu_tier=self.gpu_tier,
            gpu_name=self.gpu_name,
            elapsed_s=elapsed_s,
            cu_rate_per_hr=self.cu_rate_per_hr,
            estimated_cus=estimated,
            phase_cap_cus=self.phase_cap_cus,
            safety_margin_cus=self.safety_margin_cus,
            remaining_cus=remaining,
            should_stop=should_stop,
            reason=reason,
        )

    def check_and_handle(self) -> CUBudgetSnapshot:
        snap = self.snapshot()
        if snap.should_stop and not self._stop_triggered:
            self._stop_triggered = True
            logger.warning(
                "Watchdog stopping phase=%s reason=%s elapsed=%.1fs est_cus=%.3f/%.2f",
                snap.phase,
                snap.reason,
                snap.elapsed_s,
                snap.estimated_cus,
                snap.phase_cap_cus,
            )
            if self.on_before_stop is not None:
                self.on_before_stop(snap)
        return snap

    def log_status(self) -> CUBudgetSnapshot:
        snap = self.snapshot()
        logger.info(
            "[CU Watchdog] phase=%s gpu=%s rate=%.2f CU/h elapsed=%.1fmin est=%.3f/%.2f CUs rem=%.2f",
            snap.phase,
            snap.gpu_tier,
            snap.cu_rate_per_hr,
            snap.elapsed_s / 60.0,
            snap.estimated_cus,
            snap.phase_cap_cus,
            snap.remaining_cus,
        )
        return snap
