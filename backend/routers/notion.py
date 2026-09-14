"""Owner-authenticated Notion OAuth & incremental chunked sync routes."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services import embeddings, rag
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.memory_os import resolve_persona_tenant_id
from services.notion import (
    chunk_notion_text,
    exchange_notion_code,
    get_notion_oauth_url,
    search_notion_pages,
)
from services.token_crypto import decrypt_secret, encrypt_secret

router = APIRouter(prefix="/api/notion", tags=["Notion"])


class NotionSyncRequest(BaseModel):
    persona_handle: str
    code: Optional[str] = None


def _extract_page_title(page: dict) -> str:
    props = page.get("properties") if isinstance(page.get("properties"), dict) else {}
    for prop in props.values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            items = prop.get("title") or []
            return "".join(str(t.get("plain_text") or "") for t in items).strip()
    return "Untitled Notion page"


@router.get("/sync")
async def get_notion_sync(
    persona_handle: str = Query(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    await require_persona_owner(db, persona_handle, user)
    oauth_url = await get_notion_oauth_url(persona_handle)
    if not oauth_url:
        return {"status": "not_configured", "message": "Notion OAuth credentials not configured"}
    return {"status": "ready", "oauth_url": oauth_url}


@router.post("/sync")
async def post_notion_sync(
    req: NotionSyncRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    last_cursor: str | None = None

    if req.code:
        token_data = await exchange_notion_code(req.code)
        if not token_data or not token_data.get("access_token"):
            raise HTTPException(status_code=400, detail="Failed to exchange OAuth code")
        access_token = str(token_data["access_token"])
        try:
            enc_access = encrypt_secret(access_token)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        await db.execute(
            text(
                """
                INSERT INTO connector_tokens (persona_id, tenant_id, provider, encrypted_access_token)
                VALUES (:persona_id, :tenant_id, 'notion', :enc_access)
                ON CONFLICT (persona_id, provider) DO UPDATE
                SET tenant_id = EXCLUDED.tenant_id,
                    encrypted_access_token = EXCLUDED.encrypted_access_token,
                    updated_at = NOW()
                """
            ),
            {"persona_id": persona.id, "tenant_id": tenant_id, "enc_access": enc_access},
        )
        await db.commit()
    else:
        res = await db.execute(
            text(
                "SELECT encrypted_access_token, cursor_state FROM connector_tokens "
                "WHERE persona_id = :persona_id AND provider = 'notion' LIMIT 1"
            ),
            {"persona_id": persona.id},
        )
        row = res.fetchone()
        if not row:
            raise HTTPException(status_code=400, detail="Authorization code required")
        try:
            access_token = decrypt_secret(row.encrypted_access_token)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if isinstance(row.cursor_state, dict):
            last_cursor = row.cursor_state.get("last_edited_time")

    pages = await search_notion_pages(access_token, last_edited_after=last_cursor)
    saved_chunks = 0
    max_edited = last_cursor or ""
    cast_type = await rag._detect_embedding_cast(db)
    await set_tenant_local(db, tenant_id)
    for page in pages:
        page_id = str(page.get("id") or "").strip()
        if not page_id:
            continue
        title = _extract_page_title(page)
        edited = str(page.get("last_edited_time") or "")
        if edited > max_edited:
            max_edited = edited
        for idx, chunk in enumerate(chunk_notion_text(title)):
            ext_id = f"{page_id}:{idx}"
            vec = await embeddings.embed_text(chunk, task_type="RETRIEVAL_DOCUMENT", timeout_s=2.5)
            vec_literal = rag.format_pgvector(vec) if vec is not None else None
            embed_model = embeddings.EMBEDDING_MODEL if vec_literal is not None else None
            await db.execute(
                text(
                    f"""
                    INSERT INTO persona_memories (
                        persona_id, tenant_id, source_type, external_id,
                        narrative_text, embedding, embedding_model, metadata
                    )
                    VALUES (
                        :persona_id, :tenant_id, 'notion', :external_id,
                        :text, CAST(:embedding AS {cast_type}), :embedding_model, CAST(:metadata AS jsonb)
                    )
                    ON CONFLICT (persona_id, source_type, external_id) WHERE external_id IS NOT NULL
                    DO UPDATE SET narrative_text = EXCLUDED.narrative_text,
                                  embedding = COALESCE(EXCLUDED.embedding, persona_memories.embedding),
                                  embedding_model = COALESCE(EXCLUDED.embedding_model, persona_memories.embedding_model),
                                  metadata = EXCLUDED.metadata
                    """
                ),
                {
                    "persona_id": persona.id,
                    "tenant_id": tenant_id,
                    "external_id": ext_id,
                    "text": chunk,
                    "embedding": vec_literal,
                    "embedding_model": embed_model,
                    "metadata": json.dumps({"page_id": page_id, "last_edited_time": edited}),
                },
            )
            saved_chunks += 1

    if max_edited:
        await db.execute(
            text(
                "UPDATE connector_tokens SET cursor_state = CAST(:cursor AS jsonb), updated_at = NOW() "
                "WHERE persona_id = :persona_id AND provider = 'notion'"
            ),
            {"persona_id": persona.id, "cursor": json.dumps({"last_edited_time": max_edited})},
        )
    await db.commit()
    return {"status": "synced", "count": len(pages), "chunks_saved": saved_chunks}
