"""Single-process LiveKit Agents 1.x voice worker tuned for LiveKit Cloud and 1 GB VMs."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from typing import Any

# Disable LiveKit's ~450 MB local turn-detector preload before importing agents.
os.environ.setdefault("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE", "0")

import httpx
from dotenv import load_dotenv
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentSession,
    AutoSubscribe,
    JobContext,
    JobExecutorType,
    JobProcess,
    WorkerOptions,
    cli,
    inference,
    llm,
)
from livekit.plugins import groq, silero

from agent.twin_llm import TwinBrainLLM
from agent.twin_tools import TwinToolContext, build_twin_tools
from agent.twin_tts import DEFAULT_EDGE_VOICE, TwinTTS

load_dotenv()

logger = logging.getLogger(__name__)

BACKEND_API_URL = os.environ.get("API_BASE_URL", "http://localhost:8000").strip().rstrip("/")
INTERNAL_API_SECRET = os.environ.get("INTERNAL_API_SECRET", "").strip()
DEFAULT_PERSONA_HANDLE = os.environ.get("PERSONA_HANDLE", "harshal").strip().lower()
LIVEKIT_MODE = os.environ.get("LIVEKIT_MODE", "cloud").strip().lower() or "cloud"
LIVEKIT_AGENT_NAME = os.environ.get("LIVEKIT_AGENT_NAME", "parame-twin").strip() or "parame-twin"

DEFAULT_PERSONA_PROMPT = (
    "You are a conversational AI digital twin. "
    "Speak in concise, natural sentences (1-2 sentences at a time) in first person."
)


def _is_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def parse_dispatch_metadata(
    raw_metadata: str | None,
    *,
    default_handle: str,
    default_session_id: str,
) -> tuple[str, str]:
    """Parse JSON RoomAgentDispatch metadata (or plain handle string) safely."""
    text = (raw_metadata or "").strip()
    if not text:
        return default_handle, default_session_id
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return default_handle, default_session_id
        if isinstance(data, dict):
            handle = str(data.get("persona_handle") or default_handle).strip().lower()
            session_id = str(data.get("session_id") or default_session_id).strip()
            return handle or default_handle, session_id or default_session_id
    return text.lower(), default_session_id


def build_turn_handling(livekit_mode: str) -> dict[str, Any]:
    """Use cloud-only TurnDetector v1 in LiveKit Cloud; VAD endpointing otherwise."""
    if livekit_mode.strip().lower() == "cloud":
        has_creds = bool(
            (
                os.environ.get("LIVEKIT_INFERENCE_API_KEY", "").strip()
                or os.environ.get("LIVEKIT_API_KEY", "").strip()
            )
            and (
                os.environ.get("LIVEKIT_INFERENCE_API_SECRET", "").strip()
                or os.environ.get("LIVEKIT_API_SECRET", "").strip()
            )
        )
        if has_creds:
            return {
                "turn_detection": inference.TurnDetector(
                    version="v1",
                    local_fallback=False,
                )
            }
        logger.warning(
            "LIVEKIT_MODE=cloud but LiveKit inference credentials are missing; "
            "falling back to VAD endpointing to avoid loading the ~450 MB local model."
        )
    return {"turn_detection": "vad", "min_endpointing_delay": 0.55}


async def fetch_persona_from_backend(handle: str, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Fetch public persona configuration from GET /api/personas/{handle}."""
    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=5.0)
    try:
        resp = await http_client.get(f"{BACKEND_API_URL}/api/personas/{handle}")
        if resp.status_code == 200:
            data = resp.json()
            return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Failed to fetch persona '%s': %s", handle, type(exc).__name__)
    finally:
        if owns:
            await http_client.aclose()
    return {}


async def log_turn(
    api_base_url: str,
    internal_secret: str,
    *,
    persona_id: str,
    session_id: str,
    sender_type: str,
    message_text: str,
    channel: str = "voice",
    is_audio: bool = True,
    audio_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Log conversation turns solely via POST /internal/logs (never /api/twin/chat)."""
    if not internal_secret.strip() or not _is_uuid(persona_id) or not message_text.strip():
        return False

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=8.0)
    try:
        resp = await http_client.post(
            f"{api_base_url.strip().rstrip('/')}/internal/logs",
            headers={"X-Internal-Secret": internal_secret.strip()},
            json={
                "persona_id": str(persona_id),
                "channel": channel,
                "session_id": session_id,
                "sender_type": sender_type,
                "message_text": message_text,
                "is_audio": is_audio,
                "audio_url": audio_url,
            },
        )
        return resp.status_code == 200
    except Exception as exc:
        logger.warning("Failed to log turn via /internal/logs: %s", type(exc).__name__)
        return False
    finally:
        if owns:
            await http_client.aclose()


async def report_latency(
    api_base_url: str,
    internal_secret: str,
    *,
    persona_id: str,
    tier: str | None,
    e2e_ms: float | None = None,
    stt_ms: float | None = None,
    llm_ttft_ms: float | None = None,
    tts_ttfb_ms: float | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Post per-turn latency metrics to POST /internal/latency."""
    if not internal_secret.strip() or not _is_uuid(persona_id):
        return False
    if all(v is None for v in (e2e_ms, stt_ms, llm_ttft_ms, tts_ttfb_ms)):
        return False

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=8.0)
    try:
        resp = await http_client.post(
            f"{api_base_url.strip().rstrip('/')}/internal/latency",
            headers={"X-Internal-Secret": internal_secret.strip()},
            json={
                "persona_id": str(persona_id),
                "tier": tier,
                "e2e_ms": e2e_ms,
                "stt_ms": stt_ms,
                "llm_ttft_ms": llm_ttft_ms,
                "tts_ttfb_ms": tts_ttfb_ms,
            },
        )
        return resp.status_code == 200
    except Exception as exc:
        logger.warning("Failed to report latency via /internal/latency: %s", type(exc).__name__)
        return False
    finally:
        if owns:
            await http_client.aclose()


def _sec_to_ms(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return round(float(value) * 1000.0, 2)
    return None


def extract_brain_ttft_ms(timings: dict[str, float]) -> float | None:
    """Read TwinBrain's llm_ttft_ms key while preserving valid 0.0 values."""
    val = timings.get("llm_ttft_ms")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return None


def merge_turn_timings(
    metrics: dict[str, Any] | None,
    last_timings: dict[str, float | None],
) -> tuple[float | None, float | None, float | None, float | None]:
    """Combine LiveKit ChatMessage.metrics with callback timings using explicit None checks."""
    data = metrics or {}
    e2e_ms = _sec_to_ms(data.get("e2e_latency"))
    stt_ms = _sec_to_ms(data.get("transcription_delay"))
    metric_llm = _sec_to_ms(data.get("llm_node_ttft"))
    metric_tts = _sec_to_ms(data.get("tts_node_ttfb"))
    llm_ttft_ms = metric_llm if metric_llm is not None else last_timings.get("llm_ttft_ms")
    tts_ttfb_ms = metric_tts if metric_tts is not None else last_timings.get("tts_ttfb_ms")
    return e2e_ms, stt_ms, llm_ttft_ms, tts_ttfb_ms


def prewarm(proc: JobProcess) -> None:
    """Load Silero VAD once inside the single worker process with crisp turn-taking thresholds."""
    proc.userdata["vad"] = silero.VAD.load(
        min_speech_duration=0.08,
        min_silence_duration=0.38,
        prefix_padding_duration=0.35,
        activation_threshold=0.58,
        deactivation_threshold=0.38,
    )


async def entrypoint(ctx: JobContext) -> None:
    """Main LiveKit Agents 1.x voice call entrypoint."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    persona_handle, session_id = parse_dispatch_metadata(
        ctx.job.metadata,
        default_handle=DEFAULT_PERSONA_HANDLE,
        default_session_id=ctx.room.name,
    )

    persona = await fetch_persona_from_backend(persona_handle)
    persona_id = str(persona.get("id") or "")
    display_name = str(persona.get("display_name") or persona_handle.capitalize())
    instructions = str(persona.get("system_prompt") or DEFAULT_PERSONA_PROMPT)
    voice_cfg = persona.get("voice_config") if isinstance(persona.get("voice_config"), dict) else {}
    voice = str(voice_cfg.get("voice") or DEFAULT_EDGE_VOICE)

    vad = ctx.proc.userdata.get("vad") or silero.VAD.load(
        min_speech_duration=0.08,
        min_silence_duration=0.38,
        prefix_padding_duration=0.35,
        activation_threshold=0.58,
        deactivation_threshold=0.38,
    )
    memory_cache: dict[str, dict[str, Any]] = {}
    last_timings: dict[str, float | None] = {"llm_ttft_ms": None, "tts_ttfb_ms": None}

    def _on_brain_timings(timings: dict[str, float]) -> None:
        ttft = extract_brain_ttft_ms(timings)
        if ttft is not None:
            last_timings["llm_ttft_ms"] = ttft

    def _on_tts_ttfb(ttfb_ms: float) -> None:
        last_timings["tts_ttfb_ms"] = round(ttfb_ms, 2)

    brain_llm = TwinBrainLLM(
        api_base_url=BACKEND_API_URL,
        internal_secret=INTERNAL_API_SECRET,
        persona_handle=persona_handle,
        session_id=session_id,
        room=ctx.room,
        memory_cache=memory_cache,
        on_timings=_on_brain_timings,
    )
    twin_tts = TwinTTS(
        api_base_url=BACKEND_API_URL,
        persona_handle=persona_handle,
        voice=voice,
        on_ttfb=_on_tts_ttfb,
    )
    # Fetch initial voice tier hint once; TwinTTS confirms and locks the real X-TTS-Tier on turn 1.
    await twin_tts.resolve_tier()

    # Use deterministic low-latency VAD endpointing so replies start briskly after speech ends.
    use_cloud_turn_detector = os.environ.get("USE_CLOUD_TURN_DETECTOR", "0").strip() == "1"
    turn_kwargs = build_turn_handling(LIVEKIT_MODE) if use_cloud_turn_detector else {"turn_detection": "vad"}
    bio_hint = str(persona.get("bio") or "").strip()[:140]
    stt_prompt = (
        f"Natural spoken English conversation with {display_name}'s AI digital twin."
        + (f" Context: {bio_hint}" if bio_hint else "")
    )
    session = AgentSession(
        vad=vad,
        stt=groq.STT(
            model="whisper-large-v3-turbo",
            language="en",
            detect_language=False,
            prompt=stt_prompt,
        ),
        llm=brain_llm,
        tts=twin_tts,
        preemptive_generation=True,
        min_endpointing_delay=0.35,
        max_endpointing_delay=1.1,
        allow_interruptions=True,
        min_interruption_duration=0.25,
        min_interruption_words=1,
        false_interruption_timeout=0.9,
        resume_false_interruption=True,
        aec_warmup_duration=0.4,
        **turn_kwargs,
    )

    async def _play_filler(filler_name: str) -> None:
        frames = twin_tts.load_filler(filler_name)
        if not frames:
            return

        async def _frame_iter():
            for frame in frames:
                yield frame

        await session.say("", audio=_frame_iter(), allow_interruptions=True, add_to_chat_ctx=False)

    async def _announce(message: str) -> None:
        await session.say(message, allow_interruptions=True, add_to_chat_ctx=True)

    tool_ctx = TwinToolContext(
        api_base_url=BACKEND_API_URL,
        persona_handle=persona_handle,
        persona_id=persona_id,
        session_id=session_id,
        internal_secret=INTERNAL_API_SECRET,
        memory_cache=memory_cache,
        room=ctx.room,
        play_filler=_play_filler,
        announce_fn=_announce,
    )
    tools = build_twin_tools(tool_ctx)
    agent = Agent(instructions=instructions, tools=tools)

    pending_tasks: set[asyncio.Task[Any]] = set()

    def _spawn(coro: Any) -> None:
        task = asyncio.create_task(coro)
        pending_tasks.add(task)
        task.add_done_callback(pending_tasks.discard)

    @session.on("conversation_item_added")
    def _on_conversation_item_added(event: Any) -> None:
        item = getattr(event, "item", None)
        if not isinstance(item, llm.ChatMessage):
            return
        text = (item.text_content or "").strip()
        if not text:
            return
        if item.role == "user":
            _spawn(
                log_turn(
                    BACKEND_API_URL,
                    INTERNAL_API_SECRET,
                    persona_id=persona_id,
                    session_id=session_id,
                    sender_type="user",
                    message_text=text,
                    channel="voice",
                    is_audio=True,
                )
            )
        elif item.role == "assistant":
            _spawn(
                log_turn(
                    BACKEND_API_URL,
                    INTERNAL_API_SECRET,
                    persona_id=persona_id,
                    session_id=session_id,
                    sender_type="persona",
                    message_text=text,
                    channel="voice",
                    is_audio=True,
                )
            )
            e2e_ms, stt_ms, llm_ttft_ms, tts_ttfb_ms = merge_turn_timings(
                item.metrics,
                last_timings,
            )
            last_timings["llm_ttft_ms"] = None
            last_timings["tts_ttfb_ms"] = None
            _spawn(
                report_latency(
                    BACKEND_API_URL,
                    INTERNAL_API_SECRET,
                    persona_id=persona_id,
                    tier=twin_tts.locked_tier,
                    e2e_ms=e2e_ms,
                    stt_ms=stt_ms,
                    llm_ttft_ms=llm_ttft_ms,
                    tts_ttfb_ms=tts_ttfb_ms,
                )
            )

    await session.start(agent=agent, room=ctx.room)
    await session.say(
        f"Hey there! I'm {display_name}'s digital twin. What would you like to talk about?",
        allow_interruptions=True,
        add_to_chat_ctx=True,
    )


if __name__ == "__main__":
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
            job_executor_type=JobExecutorType.THREAD,
            num_idle_processes=0,
            agent_name=LIVEKIT_AGENT_NAME,
        )
    )
