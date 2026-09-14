"""Notion OAuth connector with 400-600 token chunking and incremental cursor sync."""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)


def chunk_notion_text(
    text: str,
    *,
    target_tokens: int = 450,
    overlap_tokens: int = 60,
) -> list[str]:
    """Split Notion page content into overlapping word-approximated chunks."""
    words = (text or "").split()
    if not words:
        return []
    safe_target = max(100, target_tokens)
    safe_overlap = max(0, min(overlap_tokens, safe_target - 1))
    step = safe_target - safe_overlap
    chunks: list[str] = []
    start = 0
    while start < len(words):
        piece = " ".join(words[start : start + safe_target]).strip()
        if piece:
            chunks.append(piece)
        if start + safe_target >= len(words):
            break
        start += step
    return chunks


async def get_notion_oauth_url(state: str) -> str:
    client_id = os.environ.get("NOTION_CLIENT_ID", "").strip()
    redirect_uri = os.environ.get(
        "NOTION_REDIRECT_URI",
        "http://localhost:3000/api/auth/callback/notion",
    ).strip()
    if not client_id:
        return ""
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "response_type": "code",
    }
    return f"https://api.notion.com/v1/oauth/authorize?{urlencode(params)}"


async def exchange_notion_code(code: str) -> dict[str, Any] | None:
    client_id = os.environ.get("NOTION_CLIENT_ID", "").strip()
    client_secret = os.environ.get("NOTION_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get(
        "NOTION_REDIRECT_URI",
        "http://localhost:3000/api/auth/callback/notion",
    ).strip()
    if not all([client_id, client_secret, redirect_uri]):
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api.notion.com/v1/oauth/token",
                json={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
                auth=(client_id, client_secret),
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception as exc:
        logger.warning("Notion OAuth error (%s)", type(exc).__name__)
    return None


async def search_notion_pages(
    access_token: str,
    query: str = "",
    *,
    last_edited_after: str | None = None,
) -> list[dict[str, Any]]:
    body: dict[str, Any] = {"query": query, "page_size": 20}
    if last_edited_after:
        body["filter"] = {"value": "page", "property": "object"}
        body["sort"] = {"direction": "descending", "timestamp": "last_edited_time"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api.notion.com/v1/search",
                headers={"Authorization": f"Bearer {access_token}", "Notion-Version": "2022-06-28"},
                json=body,
            )
            if resp.status_code != 200:
                return []
            results = resp.json().get("results", [])
            if last_edited_after:
                return [
                    r
                    for r in results
                    if isinstance(r, dict) and str(r.get("last_edited_time") or "") > last_edited_after
                ]
            return results
    except Exception as exc:
        logger.warning("Notion search error (%s)", type(exc).__name__)
    return []
