"""Cross-encoder reranker adapter (Voyage rerank-3-lite -> Jina -> none) capped at 350 ms."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

RERANK_TIMEOUT_S = 0.35


@dataclass(slots=True)
class RerankCandidate:
    id: str
    text: str
    score: float = 0.0


async def rerank_candidates(
    query: str,
    candidates: list[RerankCandidate],
    *,
    top_k: int = 3,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[RerankCandidate], float]:
    """Rerank up to 20 candidates cleanly; degrades to input order on timeout/unset."""
    t0 = time.perf_counter()
    if not candidates:
        return [], 0.0

    provider = os.environ.get("RERANK_PROVIDER", "none").strip().lower()
    if provider == "voyage":
        api_key = os.environ.get("VOYAGE_API_KEY", "").strip()
        if api_key:
            owns = client is None
            http_client = client or httpx.AsyncClient(timeout=RERANK_TIMEOUT_S)
            try:
                resp = await http_client.post(
                    "https://api.voyageai.com/v1/rerank",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": "rerank-3-lite",
                        "query": query,
                        "documents": [c.text for c in candidates],
                        "top_k": top_k,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json().get("data", [])
                    ordered = [
                        candidates[int(row["index"])]
                        for row in data
                        if isinstance(row, dict) and 0 <= int(row.get("index", -1)) < len(candidates)
                    ]
                    if ordered:
                        return ordered, round((time.perf_counter() - t0) * 1000.0, 1)
            except Exception as exc:
                logger.debug("Voyage rerank skipped (%s)", type(exc).__name__)
            finally:
                if owns:
                    await http_client.aclose()

    if provider == "jina":
        api_key = os.environ.get("JINA_API_KEY", "").strip()
        if api_key:
            owns = client is None
            http_client = client or httpx.AsyncClient(timeout=RERANK_TIMEOUT_S)
            try:
                resp = await http_client.post(
                    "https://api.jina.ai/v1/rerank",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": "jina-reranker-v2-base-multilingual",
                        "query": query,
                        "documents": [c.text for c in candidates],
                        "top_n": top_k,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json().get("results", [])
                    ordered = [
                        candidates[int(row["index"])]
                        for row in data
                        if isinstance(row, dict) and 0 <= int(row.get("index", -1)) < len(candidates)
                    ]
                    if ordered:
                        return ordered, round((time.perf_counter() - t0) * 1000.0, 1)
            except Exception as exc:
                logger.debug("Jina rerank skipped (%s)", type(exc).__name__)
            finally:
                if owns:
                    await http_client.aclose()

    return candidates[:top_k], round((time.perf_counter() - t0) * 1000.0, 1)
