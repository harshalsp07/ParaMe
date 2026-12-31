"""Owner self-improving flywheel: list, answer (with Memory OS embedding & tenant_id), and dismiss gaps."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from routers.songs import VISITOR_COOKIE_NAME, verify_visitor_cookie
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.env import extract_client_ip
from services.memory_os import MemCellDraft, resolve_persona_tenant_id, retain_memory
from services.redis_cache import shared_redis
from services.turnstile import verify_turnstile_token

router = APIRouter(prefix="/api/flywheel", tags=["Flywheel"])

FLYWHEEL_ASK_RATE_LIMIT = 5
FLYWHEEL_ASK_WINDOW_S = 600


class PublicAskRequest(BaseModel):
    persona_handle: str
    question: str = Field(..., min_length=3, max_length=500)
    turnstile_token: str | None = None
    visitor_id: str | None = None


class AnswerQuestionRequest(BaseModel):
    persona_handle: str
    answer_text: str = Field(..., min_length=1, max_length=4000)


class DismissQuestionRequest(BaseModel):
    persona_handle: str


@router.post("/ask")
async def ask_real_me(
    req: PublicAskRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Public visitor endpoint queueing a question for the creator's Knowledge Vault."""
    clean_handle = req.persona_handle.strip().lower()
    clean_q = req.question.strip()
    if len(clean_q) < 3:
        raise HTTPException(status_code=422, detail="Question must be at least 3 characters.")

    remote_ip = extract_client_ip(request)
    if not await verify_turnstile_token(
        req.turnstile_token,
        remote_ip=remote_ip,
        expected_action="flywheel_ask",
    ):
        raise HTTPException(status_code=403, detail="Bot verification failed. Please retry.")

    p_res = await db.execute(
        text(
            """
            SELECT id, tenant_id, display_name, is_public
            FROM personas
            WHERE LOWER(handle) = :handle AND is_public = true
            LIMIT 1
            """
        ),
        {"handle": clean_handle},
    )
    persona = p_res.fetchone()
    if persona is None or getattr(persona, "is_public", True) is False:
        raise HTTPException(status_code=404, detail="Persona not found")

    cookies = getattr(request, "cookies", None) or {}
    cookie_vid = verify_visitor_cookie(cookies.get(VISITOR_COOKIE_NAME))
    rl_subject = cookie_vid or (req.visitor_id.strip()[:64] if req.visitor_id and req.visitor_id.strip() else remote_ip)
    allowed = await shared_redis.incr_sliding_window(
        f"parame:fw_ask:{clean_handle}:{rl_subject}",
        limit=FLYWHEEL_ASK_RATE_LIMIT,
        window_s=FLYWHEEL_ASK_WINDOW_S,
    )
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many questions right now. Please wait a few minutes.")

    tenant_id = getattr(persona, "tenant_id", None)
    if tenant_id is not None:
        await set_tenant_local(db, tenant_id)
    display_name = str(getattr(persona, "display_name", None) or clean_handle)

    existing_res = await db.execute(
        text(
            """
            SELECT id
            FROM unanswered_questions
            WHERE persona_id = :pid
              AND status = 'open'
              AND LOWER(TRIM(question)) = LOWER(TRIM(:q))
            LIMIT 1
            """
        ),
        {"pid": persona.id, "q": clean_q},
    )
    existing = existing_res.fetchone()
    if existing is not None:
        return JSONResponse(
            status_code=200,
            content={
                "status": "already_queued",
                "question_id": str(existing.id),
                "display_name": display_name,
            },
        )

    ins_res = await db.execute(
        text(
            """
            INSERT INTO unanswered_questions (persona_id, tenant_id, question, max_rag_score, status)
            VALUES (:pid, :tid, :q, 0.0, 'open')
            ON CONFLICT (persona_id, LOWER(TRIM(question))) WHERE status = 'open'
            DO NOTHING
            RETURNING id
            """
        ),
        {"pid": persona.id, "tid": tenant_id, "q": clean_q},
    )
    inserted = ins_res.fetchone()
    if inserted is None:
        raced_res = await db.execute(
            text(
                """
                SELECT id
                FROM unanswered_questions
                WHERE persona_id = :pid
                  AND status = 'open'
                  AND LOWER(TRIM(question)) = LOWER(TRIM(:q))
                LIMIT 1
                """
            ),
            {"pid": persona.id, "q": clean_q},
        )
        raced = raced_res.fetchone()
        await db.commit()
        return JSONResponse(
            status_code=200,
            content={
                "status": "already_queued",
                "question_id": str(raced.id) if raced is not None else "",
                "display_name": display_name,
            },
        )

    await db.commit()
    return JSONResponse(
        status_code=201,
        content={
            "status": "queued",
            "question_id": str(inserted.id),
            "display_name": display_name,
        },
    )


@router.get("/questions")
async def list_unanswered_questions(
    persona_handle: str = Query(...),
    status_filter: str = Query(default="all", alias="status", pattern="^(open|answered|dismissed|all)$"),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, persona_handle, user)
    tenant_id = getattr(persona, "tenant_id", None)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    where = "WHERE persona_id = :persona_id"
    params: dict = {"persona_id": persona.id}
    if status_filter != "all":
        where += " AND status = :status"
        params["status"] = status_filter
    res = await db.execute(
        text(
            f"""
            SELECT id, question, max_rag_score, status, answer_text, created_at
            FROM unanswered_questions
            {where}
            ORDER BY CASE WHEN status = 'open' THEN 0 ELSE 1 END, created_at DESC
            LIMIT 80
            """
        ),
        params,
    )
    rows = [
        {
            "id": str(r.id),
            "question": r.question,
            "max_rag_score": float(r.max_rag_score or 0.0),
            "status": r.status,
            "answer_text": r.answer_text,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in res.fetchall()
    ]
    c_res = await db.execute(
        text(
            """
            SELECT status, COUNT(*) AS cnt
            FROM unanswered_questions
            WHERE persona_id = :persona_id
            GROUP BY status
            """
        ),
        {"persona_id": persona.id},
    )
    counts = {"open": 0, "answered": 0, "dismissed": 0}
    for cr in c_res.fetchall():
        st = str(getattr(cr, "status", "") or "")
        if st in counts:
            counts[st] = int(getattr(cr, "cnt", 0) or 0)
    return {"questions": rows, "counts": counts}


@router.post("/questions/{question_id}/answer")
async def answer_unanswered_question(
    question_id: uuid.UUID,
    req: AnswerQuestionRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            UPDATE unanswered_questions
            SET answer_text = :answer, status = 'answered', answered_at = NOW()
            WHERE id = :qid AND persona_id = :persona_id
            RETURNING id, question
            """
        ),
        {"qid": question_id, "persona_id": persona.id, "answer": req.answer_text.strip()},
    )
    row = res.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Question not found")

    retained = await retain_memory(
        db,
        str(persona.id),
        tenant_id,
        MemCellDraft(
            narrative_text=f"Q: {row.question}\nA: {req.answer_text.strip()}",
            memory_type="qa_pair",
            source_type="flywheel",
            external_id=f"qa:{question_id}",
            entity_tags=["flywheel"],
            visibility="public",
            salience=0.75,
        ),
        embed=True,
        commit=True,
    )
    return {"status": "answered", "question_id": str(question_id), "memory_id": retained["id"]}


@router.post("/questions/{question_id}/dismiss")
async def dismiss_unanswered_question(
    question_id: uuid.UUID,
    req: DismissQuestionRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = getattr(persona, "tenant_id", None)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            UPDATE unanswered_questions
            SET status = 'dismissed'
            WHERE id = :qid AND persona_id = :persona_id
            RETURNING id
            """
        ),
        {"qid": question_id, "persona_id": persona.id},
    )
    if not res.fetchone():
        raise HTTPException(status_code=404, detail="Question not found")
    await db.commit()
    return {"status": "dismissed", "question_id": str(question_id)}
