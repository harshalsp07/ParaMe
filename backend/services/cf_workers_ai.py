"""Optional Cloudflare Workers AI client (10,000 free Neurons/day) for background tasks.

Offloads rolling TurnLedger summaries, MemCell tagging, and light reranking so
100% of Groq RPM/TPM stays reserved for sub-300ms live voice turns.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_CF_SUMMARY_MODEL = "@cf/meta/llama-3.1-8b-instruct-fast"
PostFn = Callable[[str, dict[str, str], dict[str, Any]], Awaitable[dict[str, Any]]]


class CFWorkersAIClient:
    def __init__(
        self,
        *,
        account_id: str | None = None,
        api_token: str | None = None,
        model: str | None = None,
        timeout_s: float = 8.0,
        post_fn: PostFn | None = None,
    ) -> None:
        self._account_id = (
            os.environ.get("CF_ACCOUNT_ID", "") if account_id is None else account_id
        ).strip()
        self._api_token = (
            os.environ.get("CF_WORKERS_AI_TOKEN", "") if api_token is None else api_token
        ).strip()
        self._model = (
            os.environ.get("CF_WORKERS_AI_MODEL", DEFAULT_CF_SUMMARY_MODEL) if model is None else model
        ).strip() or DEFAULT_CF_SUMMARY_MODEL
        self._timeout_s = max(1.0, float(timeout_s))
        self._post_fn = post_fn

    @property
    def enabled(self) -> bool:
        return bool(self._account_id and self._api_token)

    async def _post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        if self._post_fn is not None:
            return await self._post_fn(url, headers, payload)
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    async def run_text(self, system: str, prompt: str, *, max_tokens: int = 256) -> str | None:
        if not self.enabled:
            return None
        url = f"https://api.cloudflare.com/client/v4/accounts/{self._account_id}/ai/run/{self._model}"
        headers = {"Authorization": f"Bearer {self._api_token}", "Content-Type": "application/json"}
        payload = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt[:6000]},
            ],
            "max_tokens": max(32, min(int(max_tokens), 1024)),
        }
        try:
            data = await self._post(url, headers, payload)
            result = data.get("result") if isinstance(data, dict) else None
            if isinstance(result, dict):
                text = result.get("response")
                if isinstance(text, str) and text.strip():
                    return text.strip()
        except Exception as exc:
            logger.debug("CF Workers AI call skipped (%s)", type(exc).__name__)
        return None

    async def summarize(self, transcript: str) -> str | None:
        return await self.run_text(
            "Summarize key facts, opinions, and open follow-ups in 3 concise bullet lines. No preamble.",
            transcript,
            max_tokens=220,
        )

    async def classify_memcell(self, text: str) -> str | None:
        return await self.run_text(
            "Return ONLY one label from: fact, preference, stance, life_chapter, story, relationship, trivia.",
            text,
            max_tokens=16,
        )


shared_cf_ai = CFWorkersAIClient()
