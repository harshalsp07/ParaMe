"""Adaptive Core-Value & Identity Interview engine (6 chapters, 28 prompts + dilemma cards)."""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services.memory_extractor import extract_memcells_from_text
from services.memory_os import (
    MemCellDraft,
    normalize_entity_tags,
    normalize_memory_type,
    normalize_visibility,
    resolve_persona_tenant_id,
    retain_memory,
)
from services.rag import _coerce_id_param

logger = logging.getLogger(__name__)

CHAPTER_ORDER: tuple[str, ...] = (
    "core_values",
    "origin",
    "craft_now",
    "stances",
    "voice",
    "boundaries",
)

CHAPTER_META: dict[str, dict[str, str]] = {
    "core_values": {"label": "Values", "description": "Trade-offs, principles, and what earns your respect."},
    "origin": {"label": "Origin", "description": "Turning points, hard failures, and formative chapters."},
    "craft_now": {"label": "Craft now", "description": "Active projects and goals (tagged for 90-day review)."},
    "stances": {"label": "Stances", "description": "Contrarian takes, taste signals, and changed minds."},
    "voice": {"label": "Voice", "description": "Cadence, warmth vs. directness, and signature phrasing."},
    "boundaries": {"label": "Boundaries", "description": "Topics to decline, promises never made, private facts."},
}


@dataclass(frozen=True, slots=True)
class InterviewPrompt:
    id: str
    chapter: str
    kind: str  # open | dilemma | cadence | boundary
    text: str
    default_type: str
    default_pinned: bool = False
    default_visibility: str = "public"
    suggest_review_days: int | None = None
    option_a: str | None = None
    option_b: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "chapter": self.chapter,
            "chapter_label": CHAPTER_META[self.chapter]["label"],
            "kind": self.kind,
            "text": self.text,
            "default_type": self.default_type,
            "default_pinned": self.default_pinned,
            "default_visibility": self.default_visibility,
            "suggest_review_days": self.suggest_review_days,
            "option_a": self.option_a,
            "option_b": self.option_b,
        }


CURATED_PROMPTS: tuple[InterviewPrompt, ...] = (
    # Core Values (5)
    InterviewPrompt("cv_1", "core_values", "dilemma", "When you can only pick one for a launch: ship rough today or polish for another month?", "core_value", True, "public", None, "Ship rough and learn fast", "Polish until craft feels right"),
    InterviewPrompt("cv_2", "core_values", "open", "What three principles do you refuse to compromise on, even when it costs money or speed?", "core_value", True),
    InterviewPrompt("cv_3", "core_values", "open", "What earns your instant respect in someone you just met — and what loses it fast?", "core_value", True),
    InterviewPrompt("cv_4", "core_values", "dilemma", "In a tough call, do you trust hard numbers over lived intuition, or the reverse?", "core_value", True, "public", None, "Trust numbers first", "Trust intuition first"),
    InterviewPrompt("cv_5", "core_values", "open", "Tell me about the hardest ethical or career trade-off you ever had to make.", "experience", True),
    # Origin (5)
    InterviewPrompt("or_1", "origin", "open", "What single turning point permanently changed the direction of your work or life?", "experience", True),
    InterviewPrompt("or_2", "origin", "open", "Tell me about a failure that rewired how you build or make decisions today.", "experience"),
    InterviewPrompt("or_3", "origin", "open", "Where did you grow up or spend your most formative chapter, and what stuck with you?", "world_fact"),
    InterviewPrompt("or_4", "origin", "open", "Who shaped your thinking early on, and what habit of theirs do you still carry?", "experience"),
    InterviewPrompt("or_5", "origin", "open", "What moment made you first feel proud of something you made from scratch?", "experience"),
    # Craft Now (5)
    InterviewPrompt("cn_1", "craft_now", "open", "What are you building or obsessed with right now, and who is it for?", "state", False, "public", 90),
    InterviewPrompt("cn_2", "craft_now", "open", "Which tool, workflow, or method do you think is wildly underrated right now?", "preference", False, "public", 90),
    InterviewPrompt("cn_3", "craft_now", "open", "What 5-year problem do you want people to associate with your name?", "core_value", True),
    InterviewPrompt("cn_4", "craft_now", "open", "Describe your ideal workday from first coffee to wrapping up.", "preference"),
    InterviewPrompt("cn_5", "craft_now", "dilemma", "Do you prefer owning a small focused product deeply, or coordinating a large ambitious team?", "stance", False, "public", None, "Small focused ownership", "Large ambitious team"),
    # Stances (5)
    InterviewPrompt("st_1", "stances", "open", "What popular belief in your field do you strongly disagree with?", "stance", True),
    InterviewPrompt("st_2", "stances", "open", "What opinion did you genuinely change your mind about in the last two years?", "stance"),
    InterviewPrompt("st_3", "stances", "open", "How do you tell the difference between great taste and generic polished work?", "stance", True),
    InterviewPrompt("st_4", "stances", "dilemma", "Should AI tools try to sound effortlessly human, or clearly signal they are software?", "stance", False, "public", None, "Always signal clearly", "Blend seamlessly"),
    InterviewPrompt("st_5", "stances", "open", "Give me one piece of advice you keep repeating to friends starting out.", "stance"),
    # Voice (4)
    InterviewPrompt("vo_1", "voice", "cadence", "Explain a hard idea from your work the way you would to a smart friend over coffee.", "preference"),
    InterviewPrompt("vo_2", "voice", "cadence", "Which phrases, filler words, or buzzwords do you hate hearing — and which ones sound like you?", "preference", True),
    InterviewPrompt("vo_3", "voice", "dilemma", "When someone asks for feedback, should your twin lean warm and gentle or blunt and direct?", "preference", True, "public", None, "Warm and encouraging", "Blunt and direct"),
    InterviewPrompt("vo_4", "voice", "cadence", "What kind of humor or tone feels natural to you when chatting with a stranger?", "preference"),
    # Boundaries (4)
    InterviewPrompt("bd_1", "boundaries", "boundary", "Which topics should your twin politely decline or hand off directly to the real you?", "boundary", True),
    InterviewPrompt("bd_2", "boundaries", "boundary", "What promises must your twin NEVER make on your behalf (money, dates, endorsements, legal)?", "boundary", True),
    InterviewPrompt("bd_3", "boundaries", "boundary", "Share one personal fact your twin should know privately (`only you`) but never repeat publicly.", "world_fact", False, "owner_only"),
    InterviewPrompt("bd_4", "boundaries", "boundary", "If someone tries to trick your twin into contradicting your values, how should it push back?", "boundary", True),
)

QUICK_SPARK_IDS: tuple[str, ...] = ("cv_1", "cv_2", "or_1", "cn_1", "st_1", "bd_1")
PROMPT_BY_ID: dict[str, InterviewPrompt] = {p.id: p for p in CURATED_PROMPTS}


def compute_coverage(answered_ids: set[str]) -> dict[str, Any]:
    by_chapter: dict[str, dict[str, Any]] = {}
    total_target = len(CURATED_PROMPTS)
    total_done = 0
    for ch in CHAPTER_ORDER:
        ch_prompts = [p for p in CURATED_PROMPTS if p.chapter == ch]
        done = sum(1 for p in ch_prompts if p.id in answered_ids)
        total_done += done
        pct = round((done / len(ch_prompts)) * 100) if ch_prompts else 0
        by_chapter[ch] = {
            "label": CHAPTER_META[ch]["label"],
            "answered": done,
            "total": len(ch_prompts),
            "percent": pct,
        }
    return {
        "chapters": by_chapter,
        "answered_total": total_done,
        "prompts_total": total_target,
        "percent_total": round((total_done / total_target) * 100) if total_target else 0,
    }


def select_next_prompt(
    mode: str,
    answered_ids: set[str],
    *,
    chapter: str | None = None,
    prefer_dilemma: bool = False,
    skip_ids: set[str] | None = None,
) -> dict[str, Any] | None:
    excluded = answered_ids | (skip_ids or set())
    if mode == "quick":
        pool = [PROMPT_BY_ID[pid] for pid in QUICK_SPARK_IDS if pid not in excluded]
    elif chapter and chapter in CHAPTER_META:
        pool = [p for p in CURATED_PROMPTS if p.chapter == chapter and p.id not in excluded]
    else:
        pool = [p for p in CURATED_PROMPTS if p.id not in excluded]

    if prefer_dilemma:
        dilemmas = [p for p in pool if p.kind == "dilemma"]
        if dilemmas:
            return dilemmas[0].to_dict()
        fallback_dilemmas = [p for p in CURATED_PROMPTS if p.kind == "dilemma" and p.id not in excluded]
        if fallback_dilemmas:
            return fallback_dilemmas[0].to_dict()

    if not pool:
        # Fallback if a specific quick/chapter pool finished early.
        any_left = [p for p in CURATED_PROMPTS if p.id not in excluded]
        return any_left[0].to_dict() if any_left and mode != "quick" else None
    return pool[0].to_dict()


def get_daily_pulse_prompt(answered_ids: set[str]) -> dict[str, Any]:
    """Deterministic daily 1-question prompt preferring unanswered core values & dilemmas."""
    day_index = datetime.now(timezone.utc).timetuple().tm_yday
    remaining = [p for p in CURATED_PROMPTS if p.id not in answered_ids]
    pool = remaining or list(CURATED_PROMPTS)
    picked = pool[day_index % len(pool)]
    return picked.to_dict()


async def generate_followup_prompt(
    question_text: str,
    answer_text: str,
    chapter: str,
) -> dict[str, Any] | None:
    """Generate 1 sharp Socratic follow-up tailored to the user's answer (offline-safe)."""
    if len(answer_text.strip()) < 24:
        return None
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if api_key:
        try:
            import httpx

            async with httpx.AsyncClient(timeout=3.5) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": os.environ.get("GROQ_MODEL", "llama-3.1-8b-instant"),
                        "max_tokens": 80,
                        "temperature": 0.4,
                        "messages": [
                            {
                                "role": "system",
                                "content": "You are a crisp biographer. Ask ONE sharp follow-up question (max 22 words) that digs beneath the surface of the user's answer to uncover a concrete story or trade-off.",
                            },
                            {"role": "user", "content": f"Original question: {question_text}\nAnswer: {answer_text[:1000]}"},
                        ],
                    },
                )
                if resp.status_code == 200:
                    fq = resp.json()["choices"][0]["message"]["content"].strip().strip('"')
                    if fq:
                        return {
                            "id": f"fu_{uuid.uuid4().hex[:8]}",
                            "chapter": chapter if chapter in CHAPTER_META else "core_values",
                            "chapter_label": CHAPTER_META.get(chapter, CHAPTER_META["core_values"])["label"],
                            "kind": "open",
                            "text": fq,
                            "default_type": "experience",
                            "default_pinned": False,
                            "default_visibility": "public",
                            "suggest_review_days": None,
                            "option_a": None,
                            "option_b": None,
                        }
        except Exception:
            logger.debug("Follow-up generation failed; skipping dynamic prompt", exc_info=True)
    return None


async def extract_answer_memcells(
    *,
    chapter: str,
    question_text: str,
    answer_text: str,
    default_type: str,
    default_pinned: bool,
    default_visibility: str,
    review_days: int | None,
) -> list[dict[str, Any]]:
    cells = await extract_memcells_from_text(
        f"Question: {question_text}\nAnswer: {answer_text}",
        context_label=chapter,
    )
    if not cells:
        cells = [
            {
                "narrative_text": answer_text.strip()[:500],
                "memory_type": default_type,
                "episode_summary": question_text[:100],
                "foresight_note": f"Review in {review_days} days." if review_days else None,
                "entity_tags": [chapter],
                "visibility": default_visibility,
                "is_pinned": default_pinned,
                "salience": 0.85 if default_pinned else 0.65,
            }
        ]
    for cell in cells:
        if default_pinned and cell.get("memory_type") in ("core_value", "boundary", "stance"):
            cell["is_pinned"] = True
        cell["visibility"] = normalize_visibility(default_visibility or cell.get("visibility"))
        if review_days and not cell.get("valid_until"):
            cell["review_days"] = review_days
    return cells


def synthesize_identity_diff(
    *,
    display_name: str,
    current_prompt: str,
    current_traits: dict[str, Any],
    answers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a crisp, auditable side-by-side System Prompt + Traits diff."""
    pinned_values: list[str] = []
    boundaries: list[str] = []
    stances: list[str] = []
    voice_notes: list[str] = []
    origin_notes: list[str] = []

    for ans in answers:
        ch = ans.get("chapter", "")
        txt = (ans.get("answer_text") or "").strip()
        if not txt or ans.get("visibility") == "owner_only":
            continue
        snippet = txt[:240]
        if ch == "core_values":
            pinned_values.append(snippet)
        elif ch == "boundaries":
            boundaries.append(snippet)
        elif ch == "stances":
            stances.append(snippet)
        elif ch == "voice":
            voice_notes.append(snippet)
        elif ch in ("origin", "craft_now"):
            origin_notes.append(snippet)

    lines = [
        f"You are {display_name}'s authentic AI digital twin. Always be transparent that you are an AI digital twin.",
    ]
    if pinned_values:
        lines.append("Core Values (never violate):")
        lines.extend(f"- {v}" for v in pinned_values[:5])
    if stances:
        lines.append("Convictions & Taste:")
        lines.extend(f"- {s}" for s in stances[:4])
    if voice_notes:
        lines.append("Voice & Cadence:")
        lines.extend(f"- {v}" for v in voice_notes[:3])
    if origin_notes:
        lines.append("Current Focus & Story:")
        lines.extend(f"- {o}" for o in origin_notes[:3])
    if boundaries:
        lines.append("Strict Boundaries (decline or hand off):")
        lines.extend(f"- {b}" for b in boundaries[:4])

    proposed_prompt = "\n".join(lines).strip()
    proposed_traits = dict(current_traits or {})
    joined_low = " ".join(a.get("answer_text", "").lower() for a in answers)
    if "blunt" in joined_low or "direct" in joined_low:
        proposed_traits["directness"] = min(1.0, float(proposed_traits.get("directness", 0.5)) + 0.25)
    if "warm" in joined_low or "encouraging" in joined_low:
        proposed_traits["warmth"] = min(1.0, float(proposed_traits.get("warmth", 0.6)) + 0.2)
    if "ship rough" in joined_low:
        proposed_traits["bias_to_action"] = 0.85
    if "polish" in joined_low:
        proposed_traits["craft_bar"] = 0.9

    changes_summary: list[str] = []
    if pinned_values:
        changes_summary.append(f"Added {len(pinned_values)} core value rule(s).")
    if stances:
        changes_summary.append(f"Added {len(stances)} stance/taste cue(s).")
    if boundaries:
        changes_summary.append(f"Added {len(boundaries)} strict boundary guard(s).")
    if voice_notes:
        changes_summary.append(f"Captured {len(voice_notes)} voice & cadence note(s).")
    if not changes_summary:
        changes_summary.append("No public answers yet; keeping current prompt intact.")

    return {
        "current_prompt": current_prompt,
        "proposed_prompt": proposed_prompt if answers else current_prompt,
        "current_traits": current_traits or {},
        "proposed_traits": proposed_traits,
        "pinned_core_values": pinned_values[:6],
        "boundaries": boundaries[:6],
        "changes_summary": changes_summary,
    }


async def apply_interview_to_persona(
    db: AsyncSession,
    *,
    persona_id: str,
    tenant_id: str,
    session_id: str,
    proposed_prompt: str,
    proposed_traits: dict[str, Any],
    memcells_to_commit: list[dict[str, Any]],
) -> dict[str, Any]:
    """Transactionally update persona prompt/traits and retain approved pinned MemCells."""
    pid_param = _coerce_id_param(persona_id)
    sid_param = _coerce_id_param(session_id)

    await db.execute(
        text(
            """
            UPDATE personas
            SET system_prompt = :prompt,
                traits = CAST(:traits AS jsonb),
                updated_at = NOW()
            WHERE id = :pid
            """
        ),
        {
            "pid": pid_param,
            "prompt": proposed_prompt.strip(),
            "traits": json.dumps(proposed_traits or {}),
        },
    )

    saved_ids: list[str] = []
    for cell in memcells_to_commit:
        ntext = str(cell.get("narrative_text") or "").strip()
        if not ntext:
            continue
        valid_until = None
        review_days = cell.get("review_days")
        if isinstance(review_days, int) and review_days > 0:
            valid_until = datetime.now(timezone.utc) + timedelta(days=review_days)
        retained = await retain_memory(
            db,
            persona_id,
            tenant_id,
            MemCellDraft(
                narrative_text=ntext,
                memory_type=normalize_memory_type(cell.get("memory_type")),
                episode_summary=cell.get("episode_summary"),
                foresight_note=cell.get("foresight_note"),
                entity_tags=normalize_entity_tags(cell.get("entity_tags")),
                visibility=normalize_visibility(cell.get("visibility")),
                is_pinned=bool(cell.get("is_pinned", False)),
                salience=float(cell.get("salience", 0.8) or 0.8),
                valid_until=valid_until,
                source_type="interview",
            ),
            embed=True,
            commit=False,
        )
        saved_ids.append(retained["id"])

    await db.execute(
        text(
            """
            UPDATE identity_sessions
            SET status = 'completed',
                synthesized_prompt = :prompt,
                proposed_traits = CAST(:traits AS jsonb),
                updated_at = NOW()
            WHERE id = :sid AND persona_id = :pid
            """
        ),
        {
            "sid": sid_param,
            "pid": pid_param,
            "prompt": proposed_prompt.strip(),
            "traits": json.dumps(proposed_traits or {}),
        },
    )
    await db.commit()
    return {"status": "applied", "saved_memory_ids": saved_ids, "count": len(saved_ids)}
