"""Compatibility shim forwarding legacy rag_engine callers to embeddings + rag.

Scheduled for removal once remaining routers migrate directly to services.rag.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from services import embeddings, rag


async def generate_embedding(text_content: str) -> Optional[List[float]]:
    """Generate a 768-dim embedding via services.embeddings (returns None on error)."""
    return await embeddings.embed_text(text_content, task_type="RETRIEVAL_QUERY")


async def search_persona_memories(
    db: AsyncSession,
    persona_id: str,
    query: str,
    limit: int = 4,
) -> List[Dict[str, Any]]:
    """Run hybrid RRF memory search and return dicts matching the legacy contract."""
    hits = await rag.search_memories(db, persona_id, query, limit=limit)
    results: List[Dict[str, Any]] = []
    for hit in hits:
        payload = hit.to_dict()
        payload["similarity"] = hit.score
        results.append(payload)
    return results
