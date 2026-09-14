"""Owner-authenticated Google Photos Picker ingestion routes."""

from __future__ import annotations

import asyncio
import json
import logging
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
from services.photos import (
    create_picker_session,
    delete_picker_session,
    download_picker_image,
    exchange_google_code,
    get_google_photos_oauth_url,
    list_picker_media_items,
)
from services.storage import R2Storage, sanitize_key
from services.token_crypto import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/photos", tags=["Photos"])


class IngestRequest(BaseModel):
    persona_handle: str
    code: Optional[str] = None
    session_id: Optional[str] = None


@router.get("/ingest")
async def get_photos_ingest(
    persona_handle: str = Query(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    await require_persona_owner(db, persona_handle, user)
    oauth_url = await get_google_photos_oauth_url(persona_handle)
    if not oauth_url:
        return {"status": "not_configured", "message": "Google OAuth credentials not configured"}
    return {"status": "ready", "oauth_url": oauth_url}


@router.post("/ingest")
async def post_photos_ingest(
    req: IngestRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    access_token = ""

    if req.code:
        token_data = await exchange_google_code(req.code)
        if not token_data or not token_data.get("access_token"):
            raise HTTPException(status_code=400, detail="Failed to exchange OAuth code")
        access_token = str(token_data["access_token"])
        refresh_token = str(token_data.get("refresh_token") or "")
        try:
            enc_access = encrypt_secret(access_token)
            enc_refresh = encrypt_secret(refresh_token) if refresh_token else None
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        await db.execute(
            text(
                """
                INSERT INTO connector_tokens (persona_id, tenant_id, provider, encrypted_access_token, encrypted_refresh_token)
                VALUES (:persona_id, :tenant_id, 'google_photos', :enc_access, :enc_refresh)
                ON CONFLICT (persona_id, provider) DO UPDATE
                SET tenant_id = EXCLUDED.tenant_id,
                    encrypted_access_token = EXCLUDED.encrypted_access_token,
                    encrypted_refresh_token = COALESCE(EXCLUDED.encrypted_refresh_token, connector_tokens.encrypted_refresh_token),
                    updated_at = NOW()
                """
            ),
            {
                "persona_id": persona.id,
                "tenant_id": tenant_id,
                "enc_access": enc_access,
                "enc_refresh": enc_refresh,
            },
        )
        await db.commit()
    else:
        res = await db.execute(
            text(
                "SELECT encrypted_access_token FROM connector_tokens "
                "WHERE persona_id = :persona_id AND provider = 'google_photos' LIMIT 1"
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

    if not req.session_id:
        picker = await create_picker_session(access_token)
        if not picker:
            raise HTTPException(status_code=502, detail="Unable to create Google Photos Picker session")
        return {"status": "picker_created", "session": picker}

    items = await list_picker_media_items(access_token, req.session_id)
    storage = R2Storage()
    cast_type = await rag._detect_embedding_cast(db)
    await set_tenant_local(db, tenant_id)
    saved = 0
    for item in items:
        ext_id = str(item.get("id") or "").strip()
        if not ext_id:
            continue
        media_file = item.get("mediaFile") if isinstance(item.get("mediaFile"), dict) else {}
        base_url = str(media_file.get("baseUrl") or "")
        caption = str(media_file.get("filename") or "Selected photo memory")
        raw_bytes = await download_picker_image(access_token, base_url)
        if not raw_bytes:
            continue
        r2_key = sanitize_key("memories", persona.handle, f"photos-{ext_id}.jpg")
        try:
            await asyncio.to_thread(storage.put_bytes, "public", r2_key, raw_bytes, "image/jpeg")
            media_url = storage.public_url(r2_key)
        except Exception as exc:
            logger.warning("Photo R2 upload skipped (%s)", type(exc).__name__)
            media_url = None
        vec = await embeddings.embed_text(caption, task_type="RETRIEVAL_DOCUMENT", timeout_s=2.5)
        vec_literal = rag.format_pgvector(vec) if vec is not None else None
        embed_model = embeddings.EMBEDDING_MODEL if vec_literal is not None else None
        await db.execute(
            text(
                f"""
                INSERT INTO persona_memories (
                    persona_id, tenant_id, source_type, external_id, media_url, media_r2_key,
                    narrative_text, embedding, embedding_model, metadata
                )
                VALUES (
                    :persona_id, :tenant_id, 'google_photos', :external_id, :media_url, :r2_key,
                    :text, CAST(:embedding AS {cast_type}), :embedding_model, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (persona_id, source_type, external_id) WHERE external_id IS NOT NULL
                DO UPDATE SET media_url = EXCLUDED.media_url,
                              media_r2_key = EXCLUDED.media_r2_key,
                              embedding = COALESCE(EXCLUDED.embedding, persona_memories.embedding),
                              embedding_model = COALESCE(EXCLUDED.embedding_model, persona_memories.embedding_model)
                """
            ),
            {
                "persona_id": persona.id,
                "tenant_id": tenant_id,
                "external_id": ext_id,
                "media_url": media_url,
                "r2_key": r2_key,
                "text": caption,
                "embedding": vec_literal,
                "embedding_model": embed_model,
                "metadata": json.dumps({"picker_session_id": req.session_id}),
            },
        )
        saved += 1

    await db.commit()
    await delete_picker_session(access_token, req.session_id)
    return {"status": "ingested", "count": saved}
