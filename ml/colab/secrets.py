"""Secret resolution for Colab (google.colab.userdata) with env-var fallback.

Never prints or logs secret token values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _get_secret(name: str, default: str | None = None) -> str | None:
    """Resolve a secret from google.colab.userdata first, then process env."""
    try:
        from google.colab import userdata  # type: ignore[import-not-found]

        val = userdata.get(name)
        if val is not None and str(val).strip():
            return str(val).strip()
    except Exception:
        pass

    env_val = os.environ.get(name)
    if env_val is not None and env_val.strip():
        return env_val.strip()
    return default


@dataclass(frozen=True)
class ColabSecrets:
    hf_token: str | None
    hf_dataset_repo: str | None
    hf_model_repo: str | None
    wandb_api_key: str | None
    webhook_url: str | None

    @property
    def has_hf_dataset(self) -> bool:
        return bool(self.hf_token and self.hf_dataset_repo)

    @property
    def has_hf_model(self) -> bool:
        return bool(self.hf_token and self.hf_model_repo)

    def safe_summary(self) -> dict[str, bool]:
        """Return boolean presence map suitable for logs without exposing secrets."""
        return {
            "hf_token": bool(self.hf_token),
            "hf_dataset_repo": bool(self.hf_dataset_repo),
            "hf_model_repo": bool(self.hf_model_repo),
            "wandb_api_key": bool(self.wandb_api_key),
            "webhook_url": bool(self.webhook_url),
        }


def load_secrets() -> ColabSecrets:
    return ColabSecrets(
        hf_token=_get_secret("HF_TOKEN"),
        hf_dataset_repo=_get_secret("HF_DATASET_REPO"),
        hf_model_repo=_get_secret("HF_MODEL_REPO"),
        wandb_api_key=_get_secret("WANDB_API_KEY"),
        webhook_url=_get_secret("WEBHOOK_URL"),
    )
