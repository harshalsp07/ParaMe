"""TDD tests for WP-7 Google Photos Picker migration, connector encryption, chunking, reranker, and ingest."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.notion import chunk_notion_text
from services.photos import GOOGLE_PHOTOS_PICKER_SCOPE, get_google_photos_oauth_url
from services.reranker import RerankCandidate, rerank_candidates
from services.token_crypto import decrypt_secret, encrypt_secret


@pytest.mark.asyncio
async def test_google_photos_uses_picker_scope_never_removed_readonly(monkeypatch):
    from urllib.parse import parse_qs, urlparse

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gc-id")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "http://localhost:3000/api/auth/callback/google")
    url = await get_google_photos_oauth_url("harshal")
    parsed_scope = parse_qs(urlparse(url).query).get("scope", [])
    assert parsed_scope == [GOOGLE_PHOTOS_PICKER_SCOPE]
    assert "photospicker.mediaitems.readonly" in parsed_scope[0]
    assert "photoslibrary.readonly" not in url


def test_notion_chunker_splits_long_pages_with_overlap():
    words = [f"word{i}" for i in range(1100)]
    chunks = chunk_notion_text(" ".join(words), target_tokens=450, overlap_tokens=60)
    assert len(chunks) >= 3
    # Confirm overlap between chunk 0 and chunk 1.
    assert chunks[0].split()[-10:] == chunks[1].split()[50:60]


def test_token_crypto_roundtrip_fernet(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("CONNECTOR_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    cipher = encrypt_secret("oauth-access-token-xyz")
    assert cipher != "oauth-access-token-xyz"
    assert decrypt_secret(cipher) == "oauth-access-token-xyz"


@pytest.mark.asyncio
async def test_reranker_degrades_to_original_order_when_disabled(monkeypatch):
    monkeypatch.setenv("RERANK_PROVIDER", "none")
    cands = [
        RerankCandidate(id="a", text="first note", score=0.9),
        RerankCandidate(id="b", text="second note", score=0.5),
    ]
    out, rerank_ms = await rerank_candidates("query", cands, top_k=3)
    assert [c.id for c in out] == ["a", "b"]
    assert rerank_ms >= 0.0
