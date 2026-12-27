"""Bounded non-blocking shippers for Axiom structured logs and Langfuse LLM traces."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import secrets
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_AXIOM_INGEST_BASE = "https://api.axiom.co/v1/datasets"
DEFAULT_LANGFUSE_HOST = "https://cloud.langfuse.com"

current_request_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "parame_request_id",
    default="",
)


def make_traceparent(request_id: str | None = None) -> tuple[str, str]:
    """Build a deterministic W3C traceparent header & trace_id for Modal job propagation."""
    seed = (request_id or current_request_id.get() or "").strip()
    if seed:
        trace_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    else:
        trace_id = secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    return f"00-{trace_id}-{span_id}-01", seed or trace_id


class TelemetryShipper:
    """Zero-VM-RAM-overhead bounded queue shipper (drops instead of blocking/OOMing)."""

    def __init__(
        self,
        *,
        max_queue_size: int = 256,
        batch_size: int = 50,
        axiom_token: str | None = None,
        axiom_dataset: str | None = None,
        axiom_ingest_url: str | None = None,
        langfuse_public_key: str | None = None,
        langfuse_secret_key: str | None = None,
        langfuse_host: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max(1, max_queue_size))
        self._batch_size = max(1, batch_size)
        self._axiom_token = (
            axiom_token if axiom_token is not None else os.environ.get("AXIOM_TOKEN", "")
        ).strip()
        self._axiom_dataset = (
            axiom_dataset if axiom_dataset is not None else os.environ.get("AXIOM_DATASET", "parame")
        ).strip()
        self._axiom_ingest_url = (
            axiom_ingest_url if axiom_ingest_url is not None else os.environ.get("AXIOM_INGEST_URL", "")
        ).strip()
        self._langfuse_pub = (
            langfuse_public_key
            if langfuse_public_key is not None
            else os.environ.get("LANGFUSE_PUBLIC_KEY", "")
        ).strip()
        self._langfuse_sec = (
            langfuse_secret_key
            if langfuse_secret_key is not None
            else os.environ.get("LANGFUSE_SECRET_KEY", "")
        ).strip()
        self._langfuse_host = (
            (langfuse_host if langfuse_host is not None else os.environ.get("LANGFUSE_HOST", DEFAULT_LANGFUSE_HOST))
            .strip()
            .rstrip("/")
        )
        self._client = client

    def emit_log(self, event: dict[str, Any]) -> bool:
        """Enqueue a structured log event without ever blocking the event loop."""
        item = dict(event)
        item.setdefault("_time", time.time())
        try:
            self._queue.put_nowait(item)
            return True
        except asyncio.QueueFull:
            return False

    async def flush_once(self) -> int:
        """Drain up to batch_size log records and ship them to Axiom if configured."""
        batch: list[dict[str, Any]] = []
        while len(batch) < self._batch_size:
            try:
                batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if not batch or not self._axiom_token or not self._axiom_dataset:
            return 0

        ingest_url = (
            self._axiom_ingest_url
            or f"{DEFAULT_AXIOM_INGEST_BASE}/{self._axiom_dataset}/ingest"
        )
        ndjson = "\n".join(json.dumps(row) for row in batch) + "\n"
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=5.0)
        try:
            resp = await client.post(
                ingest_url,
                headers={
                    "Authorization": f"Bearer {self._axiom_token}",
                    "Content-Type": "application/x-ndjson",
                },
                content=ndjson.encode("utf-8"),
            )
            resp.raise_for_status()
            return len(batch)
        except Exception as exc:
            logger.debug("Axiom ingest skipped (%s)", type(exc).__name__)
            return 0
        finally:
            if owns:
                await client.aclose()

    async def emit_langfuse_trace(self, trace: dict[str, Any]) -> bool:
        """Ship one trace event to Langfuse ingestion API when keys are configured."""
        if not self._langfuse_pub or not self._langfuse_sec:
            return False
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=5.0)
        try:
            resp = await client.post(
                f"{self._langfuse_host}/api/public/ingestion",
                auth=(self._langfuse_pub, self._langfuse_sec),
                json={"batch": [{"type": "trace-create", "id": trace.get("id"), "body": trace}]},
            )
            return 200 <= resp.status_code < 300
        except Exception as exc:
            logger.debug("Langfuse trace skipped (%s)", type(exc).__name__)
            return False
        finally:
            if owns:
                await client.aclose()


telemetry = TelemetryShipper()
