"""Zero-OAuth ingestion routes for GitHub README/profile and Markdown notes with tenant_id & embeddings."""

from __future__ import annotations

import asyncio
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.memory_extractor import extract_memcells_from_text
from services.memory_os import (
    MemCellDraft,
    normalize_entity_tags,
    normalize_memory_type,
    resolve_persona_tenant_id,
    retain_memory,
)
from services.notion import chunk_notion_text

router = APIRouter(prefix="/api/ingest", tags=["Ingest"])

_GITHUB_USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


class GitHubIngestRequest(BaseModel):
    persona_handle: str
    github_username: str


class MarkdownIngestRequest(BaseModel):
    persona_handle: str
    title: str = Field(..., min_length=1, max_length=160)
    content: str = Field(..., min_length=1, max_length=200000)
    entity_tags: list[str] = Field(default_factory=list)
    extract_memcells: bool = False


class FaqItem(BaseModel):
    question: str = Field(..., min_length=2, max_length=400)
    answer: str = Field(..., min_length=2, max_length=4000)
    tags: list[str] = Field(default_factory=list)
    visibility: str = Field(default="public", pattern=r"^(public|owner_only)$")
    is_pinned: bool = False


class FaqIngestRequest(BaseModel):
    persona_handle: str
    items: list[FaqItem] = Field(..., min_length=1, max_length=100)


@router.post("/github")
async def ingest_github_profile(
    req: GitHubIngestRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    gh_user = req.github_username.strip().lstrip("@")
    if not _GITHUB_USER_RE.match(gh_user):
        raise HTTPException(status_code=400, detail="Invalid GitHub username")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            profile_resp = await client.get(
                f"https://api.github.com/users/{gh_user}",
                headers={"Accept": "application/vnd.github+json"},
            )
            if profile_resp.status_code != 200:
                raise HTTPException(status_code=404, detail="GitHub profile not found")
            profile = profile_resp.json()
            readme_resp = await client.get(
                f"https://raw.githubusercontent.com/{gh_user}/{gh_user}/main/README.md"
            )
            if readme_resp.status_code == 404:
                readme_resp = await client.get(
                    f"https://raw.githubusercontent.com/{gh_user}/{gh_user}/master/README.md"
                )
            readme = readme_resp.text[:50000] if readme_resp.status_code == 200 else ""
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Unable to reach GitHub API right now") from exc

    combined = f"GitHub @{gh_user}: {profile.get('name') or gh_user}. {profile.get('bio') or ''}\n\n{readme}"
    chunks = list(chunk_notion_text(combined))
    saved = 0
    for idx, chunk in enumerate(chunks):
        await retain_memory(
            db,
            str(persona.id),
            tenant_id,
            MemCellDraft(
                narrative_text=chunk,
                memory_type="world_fact",
                source_type="github",
                external_id=f"{gh_user}:{idx}",
                entity_tags=normalize_entity_tags(["github", gh_user.lower()]),
                metadata={"github_username": gh_user},
            ),
            embed=True,
            commit=False,
        )
        saved += 1
        await asyncio.sleep(0)
    await db.commit()
    return {"status": "ingested", "chunks_saved": saved}


@router.post("/markdown")
async def ingest_markdown_document(
    req: MarkdownIngestRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    base_tags = normalize_entity_tags(req.entity_tags or [req.title.strip().lower()[:32]])
    saved = 0

    if req.extract_memcells:
        cells = await extract_memcells_from_text(req.content, context_label=req.title.strip())
        for idx, cell in enumerate(cells):
            await retain_memory(
                db,
                str(persona.id),
                tenant_id,
                MemCellDraft(
                    narrative_text=cell["narrative_text"],
                    memory_type=normalize_memory_type(cell.get("memory_type")),
                    episode_summary=cell.get("episode_summary"),
                    foresight_note=cell.get("foresight_note"),
                    entity_tags=normalize_entity_tags(base_tags + list(cell.get("entity_tags") or [])),
                    visibility=cell.get("visibility", "public"),
                    is_pinned=bool(cell.get("is_pinned", False)),
                    salience=float(cell.get("salience", 0.6) or 0.6),
                    source_type="markdown",
                    external_id=f"md:{req.title.strip().lower()[:48]}:cell:{idx}",
                    metadata={"title": req.title.strip()},
                ),
                embed=True,
                commit=False,
            )
            saved += 1
    else:
        for idx, chunk in enumerate(chunk_notion_text(req.content)):
            await retain_memory(
                db,
                str(persona.id),
                tenant_id,
                MemCellDraft(
                    narrative_text=chunk,
                    memory_type="world_fact",
                    source_type="markdown",
                    external_id=f"md:{req.title.strip().lower()[:64]}:{idx}",
                    entity_tags=base_tags,
                    metadata={"title": req.title.strip()},
                ),
                embed=True,
                commit=False,
            )
            saved += 1

    await db.commit()
    return {"status": "ingested", "chunks_saved": saved}


@router.post("/faq")
async def ingest_faq_items(
    req: FaqIngestRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Bulk-ingest structured Q&A FAQ pairs into the persona Memory Vault."""
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    saved = 0
    for idx, item in enumerate(req.items):
        q = item.question.strip()
        a = item.answer.strip()
        if not q or not a:
            continue
        await retain_memory(
            db,
            str(persona.id),
            tenant_id,
            MemCellDraft(
                narrative_text=f"Q: {q}\nA: {a}",
                memory_type="world_fact",
                source_type="faq",
                external_id=f"faq:{idx}:{q.lower()[:48]}",
                entity_tags=normalize_entity_tags(["faq"] + list(item.tags)),
                visibility=item.visibility,
                is_pinned=item.is_pinned,
                salience=0.85 if item.is_pinned else 0.65,
                metadata={"question": q},
            ),
            embed=True,
            commit=False,
        )
        saved += 1
        await asyncio.sleep(0)
    await db.commit()
    return {"status": "ingested", "items_saved": saved}
