"""Stateless Streamable HTTP FastMCP server wired to real Neon/Memory OS v2 services."""

from __future__ import annotations

import hmac
import logging
import os
import uuid
from typing import Any

from sqlalchemy import text

logger = logging.getLogger(__name__)

MCP_TOOL_NAMES: tuple[str, ...] = (
    "ask_twin",
    "get_twin_profile",
    "recall_memory",
    "reflect_persona",
    "request_human_intro",
    "retain_memory",
)


def _check_secret(secret_or_token: str | None) -> bool:
    expected = os.environ.get("INTERNAL_API_SECRET", "").strip()
    if not expected or not secret_or_token:
        return False
    return hmac.compare_digest(secret_or_token.strip().encode("utf-8"), expected.encode("utf-8"))


def build_fastmcp_server() -> Any | None:
    """Create a stateless FastMCP('ParaMe', stateless_http=True) instance when `mcp` is installed."""
    if os.environ.get("MCP_ENABLED", "1").strip() in ("0", "false", "no"):
        return None
    try:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]
    except ImportError:
        logger.debug("Optional `mcp` package not installed; skipping /mcp mount.")
        return None

    mcp = FastMCP("ParaMe", stateless_http=True)

    @mcp.tool()
    async def ask_twin(handle: str, question: str) -> str:
        """Ask a public ParaMe AI digital twin a question grounded in Memory OS v2."""
        from db.session import AsyncSessionLocal
        from services.brain import DoneEvent, TokenEvent, TwinBrain

        clean_handle = handle.strip().lower()
        async with AsyncSessionLocal() as db:
            p_res = await db.execute(
                text("SELECT id, handle, display_name, bio, system_prompt, traits, is_public FROM personas WHERE handle = :h AND is_public = true LIMIT 1"),
                {"h": clean_handle},
            )
            persona = p_res.fetchone()
            if not persona:
                return f"Twin '{clean_handle}' was not found or is private."
            brain = TwinBrain()
            chunks: list[str] = []
            async for evt in brain.respond(
                db,
                persona,
                [],
                question.strip(),
                "mcp",
                f"mcp_{uuid.uuid4().hex[:8]}",
                include_owner_only=False,
            ):
                if isinstance(evt, TokenEvent):
                    chunks.append(evt.t)
                elif isinstance(evt, DoneEvent):
                    break
            return "".join(chunks).strip() or "No answer generated."

    @mcp.tool()
    async def get_twin_profile(handle: str) -> dict[str, Any]:
        """Return public profile, core values, and AI disclosure for a ParaMe twin."""
        from db.session import AsyncSessionLocal
        from services.memory_os import load_identity_context_block

        clean_handle = handle.strip().lower()
        async with AsyncSessionLocal() as db:
            p_res = await db.execute(
                text("SELECT id, handle, display_name, bio FROM personas WHERE handle = :h AND is_public = true LIMIT 1"),
                {"h": clean_handle},
            )
            persona = p_res.fetchone()
            if not persona:
                return {"error": f"Twin '{clean_handle}' not found or private."}
            id_block = await load_identity_context_block(db, str(persona.id), include_owner_only=False)
            return {
                "handle": persona.handle,
                "display_name": persona.display_name,
                "bio": persona.bio or "",
                "core_values": id_block.get("core_values", []),
                "url": f"/u/{persona.handle}",
                "ai_disclosure": "AI digital twin",
            }

    @mcp.tool()
    async def recall_memory(handle: str, query: str, limit: int = 5) -> dict[str, Any]:
        """Recall public memories for a twin using hybrid pgvector + FTS + 1-hop graph search."""
        from db.session import AsyncSessionLocal
        from services.memory_os import recall_memories

        clean_handle = handle.strip().lower()
        safe_limit = max(1, min(10, int(limit)))
        async with AsyncSessionLocal() as db:
            p_res = await db.execute(
                text("SELECT id FROM personas WHERE handle = :h AND is_public = true LIMIT 1"),
                {"h": clean_handle},
            )
            persona = p_res.fetchone()
            if not persona:
                return {"memories": [], "error": "Persona not found"}
            res = await recall_memories(
                db,
                str(persona.id),
                query.strip(),
                limit=safe_limit,
                include_owner_only=False,
                expand_graph=True,
                check_sufficiency=True,
            )
            return {
                "memories": [
                    {
                        "id": h.id,
                        "memory_type": h.memory_type,
                        "text": h.narrative_text,
                        "score": h.score,
                        "is_pinned": h.is_pinned,
                    }
                    for h in res["hits"]
                ]
            }

    @mcp.tool()
    async def reflect_persona(handle: str, question: str) -> dict[str, Any]:
        """Synthesize a cited answer across a twin's public memories (Hindsight Reflect)."""
        from db.session import AsyncSessionLocal
        from services.memory_os import reflect_on_memories

        clean_handle = handle.strip().lower()
        async with AsyncSessionLocal() as db:
            p_res = await db.execute(
                text("SELECT id FROM personas WHERE handle = :h AND is_public = true LIMIT 1"),
                {"h": clean_handle},
            )
            persona = p_res.fetchone()
            if not persona:
                return {"error": "Persona not found"}
            return await reflect_on_memories(db, str(persona.id), question.strip(), include_owner_only=False)

    @mcp.tool()
    async def request_human_intro(handle: str, reason: str, contact: str) -> dict[str, str]:
        """Persist a warm introduction request in conversation_logs for the twin's creator."""
        from db.session import AsyncSessionLocal

        clean_handle = handle.strip().lower()
        async with AsyncSessionLocal() as db:
            p_res = await db.execute(
                text("SELECT id FROM personas WHERE handle = :h AND is_public = true LIMIT 1"),
                {"h": clean_handle},
            )
            persona = p_res.fetchone()
            if not persona:
                return {"handle": clean_handle, "status": "not_found"}
            await db.execute(
                text(
                    """
                    INSERT INTO conversation_logs (persona_id, channel, session_id, sender_type, message_text, is_audio)
                    VALUES (:pid, 'mcp_intro', :sid, 'user', :msg, false)
                    """
                ),
                {
                    "pid": persona.id,
                    "sid": f"intro_{uuid.uuid4().hex[:10]}",
                    "msg": f"Intro request from {contact.strip()}: {reason.strip()}"[:2000],
                },
            )
            await db.commit()
            return {"handle": clean_handle, "status": "saved", "contact": contact.strip()}

    @mcp.tool()
    async def retain_memory(
        handle: str,
        narrative_text: str,
        memory_type: str = "world_fact",
        secret_or_token: str = "",
    ) -> dict[str, Any]:
        """Owner-authenticated write tool: save a new memory (requires INTERNAL_API_SECRET)."""
        if not _check_secret(secret_or_token):
            return {"status": "unauthorized", "error": "Valid owner secret required for retain_memory."}
        from db.session import AsyncSessionLocal
        from services.memory_os import (
            MemCellDraft,
            normalize_memory_type,
            resolve_persona_tenant_id,
            retain_memory as _retain,
        )

        clean_handle = handle.strip().lower()
        async with AsyncSessionLocal() as db:
            p_res = await db.execute(
                text("SELECT id FROM personas WHERE handle = :h LIMIT 1"),
                {"h": clean_handle},
            )
            persona = p_res.fetchone()
            if not persona:
                return {"status": "not_found"}
            tid = await resolve_persona_tenant_id(db, str(persona.id))
            retained = await _retain(
                db,
                str(persona.id),
                tid,
                MemCellDraft(
                    narrative_text=narrative_text.strip(),
                    memory_type=normalize_memory_type(memory_type),
                    source_type="manual",
                ),
                embed=True,
            )
            return {"status": "retained", "id": retained["id"], "memory_type": retained["memory_type"]}

    return mcp


def mount_mcp_if_available(app: Any) -> bool:
    """Mount stateless Streamable HTTP FastMCP at /mcp without polluting global CORS."""
    mcp = build_fastmcp_server()
    if mcp is None:
        return False
    try:
        mcp_app = mcp.streamable_http_app()
        app.mount("/mcp", mcp_app)
        return True
    except Exception as exc:
        logger.warning("Failed to mount FastMCP server (%s)", type(exc).__name__)
        return False
