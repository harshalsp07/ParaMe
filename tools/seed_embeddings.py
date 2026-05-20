#!/usr/bin/env python3
"""Idempotent CLI to clean unverified seed copy and backfill 768-dim embeddings.

Usage:
    python tools/seed_embeddings.py [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db.migrate import to_asyncpg_dsn  # noqa: E402
from services import embeddings, rag  # noqa: E402

logger = logging.getLogger("seed_embeddings")

LEGACY_COPY_SUBSTRING = "sub-450ms"
REPLACEMENT_COPY = (
    "Architected a full-duplex voice pipeline using Silero VAD, "
    "Groq Whisper Turbo STT, Gemini Flash LLM, and streaming TTS."
)

EmbedFn = Callable[[str, str], Awaitable[list[float] | None]]

_DETECT_CAST_SQL = """
    SELECT format_type(a.atttypid, a.atttypmod) AS embedding_type
    FROM pg_attribute a
    WHERE a.attrelid = to_regclass('persona_memories')
      AND a.attname = 'embedding'
      AND NOT a.attisdropped
    LIMIT 1
"""

_FIND_LEGACY_COPY_SQL = """
    SELECT id, narrative_text
    FROM persona_memories
    WHERE narrative_text LIKE $1
"""

_REPLACE_LEGACY_COPY_SQL = """
    UPDATE persona_memories
    SET narrative_text = $1,
        embedding = NULL
    WHERE id = $2
"""

_FIND_MISSING_EMBEDDINGS_SQL = """
    SELECT id, narrative_text
    FROM persona_memories
    WHERE embedding IS NULL
    ORDER BY created_at ASC, id ASC
"""

_UPDATE_EMBEDDING_SQL = {
    "halfvec": "UPDATE persona_memories SET embedding = CAST($1 AS halfvec) WHERE id = $2",
    "vector": "UPDATE persona_memories SET embedding = CAST($1 AS vector) WHERE id = $2",
}


async def _detect_cast(conn: Any) -> str:
    try:
        raw_type = await conn.fetchval(_DETECT_CAST_SQL)
    except Exception:
        return rag.DEFAULT_VECTOR_CAST
    if isinstance(raw_type, str):
        lowered = raw_type.lower()
        if lowered.startswith("halfvec"):
            return "halfvec"
        if lowered.startswith("vector"):
            return "vector"
    return rag.DEFAULT_VECTOR_CAST


async def replace_unverified_copy(conn: Any, *, dry_run: bool = False) -> int:
    """Replace any persona_memories row containing legacy 'sub-450ms' copy.

    Clears the row's embedding so the subsequent backfill regenerates it from
    the updated text.
    """
    rows = await conn.fetch(_FIND_LEGACY_COPY_SQL, f"%{LEGACY_COPY_SUBSTRING}%")
    if dry_run or not rows:
        return len(rows)

    updated = 0
    for row in rows:
        await conn.execute(_REPLACE_LEGACY_COPY_SQL, REPLACEMENT_COPY, row["id"])
        updated += 1
    return updated


async def backfill_embeddings(
    conn: Any,
    *,
    embed_fn: EmbedFn | None = None,
    dry_run: bool = False,
) -> tuple[int, int, int]:
    """Backfill 768-dim RETRIEVAL_DOCUMENT embeddings where embedding IS NULL.

    Returns (embedded_count, failed_count, pending_count). Rows whose embedding
    call returns None remain NULL rather than receiving a zero-vector.
    """
    rows = await conn.fetch(_FIND_MISSING_EMBEDDINGS_SQL)
    pending = len(rows)
    if dry_run or pending == 0:
        return (0, 0, pending)

    active_embed: EmbedFn = embed_fn if embed_fn is not None else embeddings.embed_text
    cast_type = await _detect_cast(conn)
    update_sql = _UPDATE_EMBEDDING_SQL[cast_type]

    embedded = 0
    failed = 0
    for row in rows:
        vector = await active_embed(row["narrative_text"], "RETRIEVAL_DOCUMENT")
        if vector is None:
            logger.warning("Skipping memory %s: embedding returned None", row["id"])
            failed += 1
            continue
        literal = rag.format_pgvector(vector)
        await conn.execute(update_sql, literal, row["id"])
        embedded += 1

    return (embedded, failed, pending)


async def run_seed_embeddings(
    database_url: str,
    *,
    dry_run: bool = False,
) -> tuple[int, int, int, int]:
    """Connect to Postgres and run copy cleanup + embedding backfill."""
    dsn = to_asyncpg_dsn(database_url)
    conn = await asyncpg.connect(dsn, statement_cache_size=0)
    try:
        replaced = await replace_unverified_copy(conn, dry_run=dry_run)
        embedded, failed, pending = await backfill_embeddings(conn, dry_run=dry_run)
        return (replaced, embedded, failed, pending)
    finally:
        await conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Clean unverified seed copy and backfill gemini-embedding-001 vectors."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report rows that would be updated without modifying the database or calling Gemini.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        logger.error("DATABASE_URL is not set.")
        return 2

    replaced, embedded, failed, pending = asyncio.run(
        run_seed_embeddings(database_url, dry_run=args.dry_run)
    )
    prefix = "[dry-run] " if args.dry_run else ""
    logger.info(
        "%sreplaced=%d pending=%d embedded=%d failed=%d",
        prefix,
        replaced,
        pending,
        embedded,
        failed,
    )
    if failed > 0 and not args.dry_run:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
