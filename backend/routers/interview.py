"""Dynamic Core-Value & Identity Interview API routes (owner-authenticated)."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.identity_interview import (
    CHAPTER_META,
    CHAPTER_ORDER,
    PROMPT_BY_ID,
    apply_interview_to_persona,
    compute_coverage,
    extract_answer_memcells,
    generate_followup_prompt,
    get_daily_pulse_prompt,
    select_next_prompt,
    synthesize_identity_diff,
)
from services.memory_os import resolve_persona_tenant_id

router = APIRouter(prefix="/api/interview", tags=["Identity Interview"])


class StartSessionRequest(BaseModel):
    persona_handle: str
    mode: str = Field(default="quick", pattern="^(quick|deep|drilldown|pulse)$")
    chapter: str | None = None


class AnswerRequest(BaseModel):
    persona_handle: str
    chapter: str
    question_id: str
    question_kind: str = Field(default="open", pattern="^(open|dilemma|cadence|boundary)$")
    question_text: str = Field(..., min_length=1, max_length=600)
    answer_text: str = Field(..., min_length=1, max_length=4000)
    visibility: str = Field(default="public", pattern="^(public|owner_only)$")
    is_pinned: bool = False
    review_days: int | None = Field(default=None, ge=1, le=365)


class NextPromptRequest(BaseModel):
    persona_handle: str
    chapter: str | None = None
    skip_id: str | None = None
    prefer_dilemma: bool = False


class SynthesizeRequest(BaseModel):
    persona_handle: str
    sample_question: str | None = Field(default=None, max_length=400)


class ApplyRequest(BaseModel):
    persona_handle: str
    proposed_prompt: str = Field(..., min_length=1, max_length=8000)
    proposed_traits: dict[str, Any] = Field(default_factory=dict)
    memcells: list[dict[str, Any]] = Field(default_factory=list)


async def _load_session_answers(db: AsyncSession, session_id: uuid.UUID, persona_id: Any) -> list[dict[str, Any]]:
    res = await db.execute(
        text(
            """
            SELECT id, chapter, question_id, question_kind, question_text, answer_text, visibility, created_at
            FROM identity_answers
            WHERE session_id = :sid AND persona_id = :pid
            ORDER BY created_at ASC
            """
        ),
        {"sid": session_id, "pid": persona_id},
    )
    return [
        {
            "id": str(r.id),
            "chapter": r.chapter,
            "question_id": r.question_id,
            "question_kind": r.question_kind,
            "question_text": r.question_text,
            "answer_text": r.answer_text,
            "visibility": r.visibility,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in res.fetchall()
    ]


@router.get("/pulse")
async def daily_pulse(
    persona_handle: str = Query(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, persona_handle, user)
    if getattr(persona, "tenant_id", None):
        await set_tenant_local(db, persona.tenant_id)
    res = await db.execute(
        text("SELECT DISTINCT question_id FROM identity_answers WHERE persona_id = :pid"),
        {"pid": persona.id},
    )
    answered_ids = {str(r.question_id) for r in res.fetchall()}
    return {
        "prompt": get_daily_pulse_prompt(answered_ids),
        "coverage": compute_coverage(answered_ids),
    }


@router.get("/sessions/current")
async def get_current_session(
    persona_handle: str = Query(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, persona_handle, user)
    if getattr(persona, "tenant_id", None):
        await set_tenant_local(db, persona.tenant_id)
    res = await db.execute(
        text(
            """
            SELECT id, mode, status, coverage, blueprint, synthesized_prompt, proposed_traits, updated_at
            FROM identity_sessions
            WHERE persona_id = :pid AND status = 'active'
            ORDER BY updated_at DESC
            LIMIT 1
            """
        ),
        {"pid": persona.id},
    )
    row = res.fetchone()
    if row is None:
        return {"session": None, "chapters": [{"id": ch, **CHAPTER_META[ch]} for ch in CHAPTER_ORDER]}
    answers = await _load_session_answers(db, row.id, persona.id)
    answered_ids = {a["question_id"] for a in answers}
    return {
        "session": {
            "id": str(row.id),
            "mode": row.mode,
            "status": row.status,
            "coverage": compute_coverage(answered_ids),
            "answers": answers,
            "next_prompt": select_next_prompt(row.mode, answered_ids),
            "synthesized_prompt": row.synthesized_prompt,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        },
        "chapters": [{"id": ch, **CHAPTER_META[ch]} for ch in CHAPTER_ORDER],
    }


@router.post("/sessions")
async def start_or_resume_session(
    req: StartSessionRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    sid = uuid.uuid4()
    coverage = compute_coverage(set())
    await db.execute(
        text(
            """
            INSERT INTO identity_sessions (id, persona_id, tenant_id, mode, status, coverage)
            VALUES (:id, :pid, :tid, :mode, 'active', CAST(:cov AS jsonb))
            """
        ),
        {"id": sid, "pid": persona.id, "tid": uuid.UUID(tenant_id), "mode": req.mode, "cov": json.dumps(coverage)},
    )
    await db.commit()
    return {
        "session": {
            "id": str(sid),
            "mode": req.mode,
            "status": "active",
            "coverage": coverage,
            "answers": [],
            "next_prompt": select_next_prompt(req.mode, set(), chapter=req.chapter),
        },
        "chapters": [{"id": ch, **CHAPTER_META[ch]} for ch in CHAPTER_ORDER],
    }


@router.post("/sessions/{session_id}/answer")
async def submit_answer(
    session_id: uuid.UUID,
    req: AnswerRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    s_res = await db.execute(
        text("SELECT id, mode FROM identity_sessions WHERE id = :sid AND persona_id = :pid LIMIT 1"),
        {"sid": session_id, "pid": persona.id},
    )
    sess = s_res.fetchone()
    if sess is None:
        raise HTTPException(status_code=404, detail="Interview session not found")

    aid = uuid.uuid4()
    chapter = req.chapter if req.chapter in CHAPTER_META else "core_values"
    await db.execute(
        text(
            """
            INSERT INTO identity_answers (
                id, session_id, persona_id, tenant_id, chapter, question_id,
                question_kind, question_text, answer_text, visibility
            )
            VALUES (
                :id, :sid, :pid, :tid, :chapter, :qid,
                :qkind, :qtext, :atext, :vis
            )
            """
        ),
        {
            "id": aid,
            "sid": session_id,
            "pid": persona.id,
            "tid": uuid.UUID(tenant_id),
            "chapter": chapter,
            "qid": req.question_id[:64],
            "qkind": req.question_kind,
            "qtext": req.question_text.strip(),
            "atext": req.answer_text.strip(),
            "vis": req.visibility,
        },
    )

    pdef = PROMPT_BY_ID.get(req.question_id)
    memcells = await extract_answer_memcells(
        chapter=chapter,
        question_text=req.question_text.strip(),
        answer_text=req.answer_text.strip(),
        default_type=pdef.default_type if pdef else "world_fact",
        default_pinned=req.is_pinned or (pdef.default_pinned if pdef else False),
        default_visibility=req.visibility,
        review_days=req.review_days if req.review_days is not None else (pdef.suggest_review_days if pdef else None),
    )

    answers = await _load_session_answers(db, session_id, persona.id)
    answered_ids = {a["question_id"] for a in answers}
    coverage = compute_coverage(answered_ids)

    await db.execute(
        text("UPDATE identity_sessions SET coverage = CAST(:cov AS jsonb), updated_at = NOW() WHERE id = :sid"),
        {"sid": session_id, "cov": json.dumps(coverage)},
    )
    await db.commit()

    followup = await generate_followup_prompt(req.question_text, req.answer_text, chapter)
    next_prompt = followup or select_next_prompt(sess.mode, answered_ids)
    return {
        "answer_id": str(aid),
        "memcells_preview": memcells,
        "coverage": coverage,
        "followup_prompt": followup,
        "next_prompt": next_prompt,
    }


@router.post("/sessions/{session_id}/next")
async def next_prompt(
    session_id: uuid.UUID,
    req: NextPromptRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    if getattr(persona, "tenant_id", None):
        await set_tenant_local(db, persona.tenant_id)
    s_res = await db.execute(
        text("SELECT id, mode FROM identity_sessions WHERE id = :sid AND persona_id = :pid LIMIT 1"),
        {"sid": session_id, "pid": persona.id},
    )
    sess = s_res.fetchone()
    if sess is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    answers = await _load_session_answers(db, session_id, persona.id)
    answered_ids = {a["question_id"] for a in answers}
    skip_ids = {req.skip_id} if req.skip_id else set()
    return {
        "next_prompt": select_next_prompt(
            sess.mode,
            answered_ids,
            chapter=req.chapter,
            prefer_dilemma=req.prefer_dilemma,
            skip_ids=skip_ids,
        )
    }


async def _preview_reply(prompt_text: str, sample_question: str) -> str:
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return "Preview requires GROQ_API_KEY on the server. Review the prompt diff below before applying."
    try:
        import httpx

        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": os.environ.get("GROQ_MODEL", "llama-3.1-8b-instant"),
                    "max_tokens": 120,
                    "temperature": 0.3,
                    "messages": [
                        {"role": "system", "content": prompt_text},
                        {"role": "user", "content": sample_question},
                    ],
                },
            )
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        pass
    return "Could not generate live preview right now."


@router.post("/sessions/{session_id}/synthesize")
async def synthesize_session(
    session_id: uuid.UUID,
    req: SynthesizeRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    if getattr(persona, "tenant_id", None):
        await set_tenant_local(db, persona.tenant_id)
    answers = await _load_session_answers(db, session_id, persona.id)
    raw_traits = getattr(persona, "traits", None) or {}
    if isinstance(raw_traits, str):
        try:
            raw_traits = json.loads(raw_traits)
        except ValueError:
            raw_traits = {}

    diff = synthesize_identity_diff(
        display_name=str(getattr(persona, "display_name", persona.handle)),
        current_prompt=str(getattr(persona, "system_prompt", "") or ""),
        current_traits=raw_traits if isinstance(raw_traits, dict) else {},
        answers=answers,
    )

    sample_q = (req.sample_question or "").strip()
    if sample_q:
        before = await _preview_reply(diff["current_prompt"] or "You are a helpful AI twin.", sample_q)
        after = await _preview_reply(diff["proposed_prompt"], sample_q)
        diff["sanity_test"] = {"question": sample_q, "before": before, "after": after}

    return diff


@router.post("/sessions/{session_id}/apply")
async def apply_session(
    session_id: uuid.UUID,
    req: ApplyRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    return await apply_interview_to_persona(
        db,
        persona_id=str(persona.id),
        tenant_id=tenant_id,
        session_id=str(session_id),
        proposed_prompt=req.proposed_prompt,
        proposed_traits=req.proposed_traits,
        memcells_to_commit=req.memcells,
    )
