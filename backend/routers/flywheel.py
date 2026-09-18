"""Owner self-improving flywheel: list, answer (with Memory OS embedding & tenant_id), and dismiss gaps."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.memory_os import MemCellDraft, resolve_persona_tenant_id, retain_memory

router = APIRouter(prefix="/api/flywheel", tags=["Flywheel"])


class AnswerQuestionRequest(BaseModel):
    persona_handle: str
    answer_text: str = Field(..., min_length=1, max_length=4000)


class DismissQuestionRequest(BaseModel):
    persona_handle: str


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
