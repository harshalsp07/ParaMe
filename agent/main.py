"""Single-process LiveKit Agents 1.x voice worker tuned for LiveKit Cloud and 1 GB VMs."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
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
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import groq, silero

try:  # Optional dependency: keep Groq fallback working when Deepgram isn't installed.
    from livekit.plugins import deepgram
except Exception:  # pragma: no cover - exercised when plugin is absent
    deepgram = None

from agent.acoustic_shield import (
    SpeakerLockFilter,
    build_room_input_options as _build_shield_room_input_options,
    build_stt as _build_shield_stt,
    build_turn_handling as _build_shield_turn_handling,
    normalize_noise_mode,
)
from agent.speculative_turn import SpeculativeTurnController
from agent.tts_chunker import GenerationEpochTracker
from agent.twin_llm import TwinBrainLLM
from agent.twin_tools import TwinToolContext, build_twin_tools
from agent.twin_tts import DEFAULT_EDGE_VOICE, DirectFishTTS, TwinTTS, is_direct_fish_enabled

load_dotenv()

logger = logging.getLogger(__name__)

BACKEND_API_URL = os.environ.get("API_BASE_URL", "http://localhost:8000").strip().rstrip("/")
INTERNAL_API_SECRET = os.environ.get("INTERNAL_API_SECRET", "").strip()
DEFAULT_PERSONA_HANDLE = os.environ.get("PERSONA_HANDLE", "harshal").strip().lower()
LIVEKIT_MODE = os.environ.get("LIVEKIT_MODE", "cloud").strip().lower() or "cloud"
LIVEKIT_AGENT_NAME = os.environ.get("LIVEKIT_AGENT_NAME", "parame-twin").strip() or "parame-twin"

DEFAULT_PERSONA_PROMPT = (
    "You are a conversational AI digital twin. "
    "Speak naturally in first person with adaptive length: keep simple greetings and "
    "small talk concise, and give fuller clear explanations when the user asks a "
    "detailed question."
)

DEFAULT_STT_LANGUAGE = "multi"
_KEYTERM_RE = re.compile(r"\b[A-Z][A-Za-z0-9&.'-]{2,}\b")
_STOPWORDS = frozenset(
    {
        "The", "This", "That", "These", "Those", "And", "But", "For", "With",
        "You", "Your", "They", "Their", "His", "Her", "Its", "Our", "Are", "Was",
        "Were", "Have", "Has", "Had", "Not", "From", "Into", "About", "When",
        "Where", "What", "Which", "Who", "How", "Why", "Can", "Could", "Would",
        "Should", "Will", "Just", "Also", "More", "Most", "Some", "Any", "All",
        "One", "Two", "Three", "New", "Now", "Then", "Than", "Very", "Like",
    }
)


def _is_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def parse_dispatch_context(
    raw_metadata: str | None,
    *,
    default_handle: str,
    default_session_id: str,
) -> tuple[str, str, str | None]:
    """Parse persona_handle, session_id, and optional visitor_id from dispatch metadata."""
    text = (raw_metadata or "").strip()
    if not text:
        return default_handle, default_session_id, None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return default_handle, default_session_id, None
        if isinstance(data, dict):
            handle = str(data.get("persona_handle") or default_handle).strip().lower()
            session_id = str(data.get("session_id") or default_session_id).strip()
            raw_vid = data.get("visitor_id")
            visitor_id = str(raw_vid).strip()[:64] if isinstance(raw_vid, str) and raw_vid.strip() else None
            return handle or default_handle, session_id or default_session_id, visitor_id
    return text.lower(), default_session_id, None


def parse_dispatch_metadata(
    raw_metadata: str | None,
    *,
    default_handle: str,
    default_session_id: str,
) -> tuple[str, str]:
    """Parse JSON RoomAgentDispatch metadata (or plain handle string) safely."""
    handle, session_id, _visitor_id = parse_dispatch_context(
        raw_metadata,
        default_handle=default_handle,
        default_session_id=default_session_id,
    )
    return handle, session_id


def _has_livekit_cloud_creds() -> bool:
    return bool(
        (
            os.environ.get("LIVEKIT_INFERENCE_API_KEY", "").strip()
            or os.environ.get("LIVEKIT_API_KEY", "").strip()
        )
        and (
            os.environ.get("LIVEKIT_INFERENCE_API_SECRET", "").strip()
            or os.environ.get("LIVEKIT_API_SECRET", "").strip()
        )
    )


def build_turn_handling(livekit_mode: str, *, mode: str = "auto", is_streaming_stt: bool = False) -> dict[str, Any]:
    """Use cloud-only TurnDetector v1 in LiveKit Cloud; preserve VAD fallback contract."""
    has_creds = _has_livekit_cloud_creds()
    if mode != "auto" or is_streaming_stt:
        return _build_shield_turn_handling(
            mode,
            livekit_mode=livekit_mode,
            is_streaming_stt=is_streaming_stt,
            has_cloud_creds=has_creds,
        )
    if livekit_mode.strip().lower() == "cloud":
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


def extract_persona_keyterms(
    persona: dict[str, Any] | None,
    display_name: str,
    *,
    limit: int = 10,
) -> list[str]:
    """Extract a concise proper-noun vocabulary list (never prose) for STT bias."""
    data = persona if isinstance(persona, dict) else {}
    candidates: list[str] = []
    raw_display = str(display_name or "").strip()
    if raw_display:
        candidates.append(raw_display)
        for part in raw_display.split():
            if len(part) >= 3:
                candidates.append(part)
    handle = str(data.get("handle") or data.get("persona_handle") or "").strip()
    if handle:
        candidates.append(handle.replace("-", " ").replace("_", " "))
    bio = str(data.get("bio") or "")
    for match in _KEYTERM_RE.findall(bio):
        word = match.strip(".'-")
        if len(word) >= 3 and word not in _STOPWORDS:
            candidates.append(word)

    result: list[str] = []
    seen: set[str] = set()
    for term in candidates:
        clean = " ".join(term.split())[:64].strip()
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(clean)
        if len(result) >= limit:
            break
    return result


def _normalize_groq_language(language: str) -> tuple[str, bool]:
    clean = (language or DEFAULT_STT_LANGUAGE).strip()
    if clean.lower() == "multi":
        return "en", True
    # Groq Whisper expects ISO-639-1 codes such as "en" or "hi".
    base = clean.split("-")[0].lower() or "en"
    return base, False


def resolve_stt_provider(persona: dict[str, Any] | None = None) -> str:
    """Resolve the active STT provider: 'deepgram' or 'groq'."""
    data = persona if isinstance(persona, dict) else {}
    voice_cfg = data.get("voice_config") if isinstance(data.get("voice_config"), dict) else {}
    requested = str(
        voice_cfg.get("stt_provider") or os.environ.get("STT_PROVIDER", "auto")
    ).strip().lower() or "auto"
    has_key = bool(os.environ.get("DEEPGRAM_API_KEY", "").strip())

    if requested in ("deepgram", "auto"):
        if deepgram is not None and has_key:
            return "deepgram"
        if requested == "deepgram":
            reason = "plugin not installed" if deepgram is None else "DEEPGRAM_API_KEY missing"
            logger.warning("STT_PROVIDER=deepgram but %s; falling back to Groq Whisper.", reason)
        return "groq"
    return "groq"


def _resolve_stt_language(persona: dict[str, Any] | None) -> str:
    data = persona if isinstance(persona, dict) else {}
    voice_cfg = data.get("voice_config") if isinstance(data.get("voice_config"), dict) else {}
    return str(
        voice_cfg.get("stt_language")
        or os.environ.get("STT_LANGUAGE", DEFAULT_STT_LANGUAGE)
        or DEFAULT_STT_LANGUAGE
    ).strip()


def build_stt(persona: dict[str, Any] | None, display_name: str) -> Any:
    """Build streaming Deepgram Nova-3 STT when available, else hardened Groq Whisper."""
    provider = resolve_stt_provider(persona)
    language = _resolve_stt_language(persona)
    keyterms = extract_persona_keyterms(persona, display_name)
    voice_cfg = (persona or {}).get("voice_config") if isinstance(persona, dict) and isinstance(persona.get("voice_config"), dict) else {}
    stt_mode = str(voice_cfg.get("stt_mode") or os.environ.get("STT_MODE", "nova3")).strip().lower() or "nova3"

    if provider == "deepgram" and deepgram is not None:
        if stt_mode == "flux" and hasattr(deepgram, "STTv2"):
            try:
                return _build_shield_stt(
                    keyterms,
                    stt_mode="flux",
                    language=language,
                    deepgram_mod=deepgram,
                )
            except Exception as exc:
                logger.warning("Deepgram Flux STT init failed (%s); falling back to Nova-3.", type(exc).__name__)
        dg_kwargs: dict[str, Any] = {
            "model": "nova-3",
            "language": language,
            "interim_results": True,
            "smart_format": True,
            "punctuate": True,
            "no_delay": True,
            "filler_words": False,
            "vad_events": True,
            "endpointing_ms": 350,
            "utterance_end_ms": 1000,
        }
        try:
            params = inspect.signature(deepgram.STT).parameters
        except (TypeError, ValueError):
            params = {}
        has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        if keyterms:
            if not params or has_var_kw or "keyterm" in params:
                dg_kwargs["keyterm"] = keyterms
            elif "keywords" in params:
                dg_kwargs["keywords"] = [(term, 1.0) for term in keyterms]
        # Older plugin releases may not accept every tuning kwarg; drop unsupported ones cleanly.
        if params and not has_var_kw:
            dg_kwargs = {k: v for k, v in dg_kwargs.items() if k in params}
        try:
            stt_obj = deepgram.STT(**dg_kwargs)
            _set_provider_tag(stt_obj, "deepgram")
            return stt_obj
        except Exception as exc:
            logger.warning("Deepgram STT init failed (%s); falling back to Groq Whisper.", type(exc).__name__)

    groq_lang, detect_language = _normalize_groq_language(language)
    vocab_prompt = f"Vocabulary: {', '.join(keyterms)}" if keyterms else ""
    groq_kwargs: dict[str, Any] = {
        "model": "whisper-large-v3-turbo",
        "language": groq_lang,
        "detect_language": detect_language,
    }
    groq_kwargs["prompt"] = vocab_prompt if vocab_prompt else NOT_GIVEN
    stt_obj = groq.STT(**groq_kwargs)
    _set_provider_tag(stt_obj, "groq")
    return stt_obj


def build_opening_greeting(persona: dict[str, Any] | None, display_name: str) -> str:
    """Build a natural, persona-aware opening greeting that always discloses AI twin status."""
    data = persona if isinstance(persona, dict) else {}
    voice_cfg = data.get("voice_config") if isinstance(data.get("voice_config"), dict) else {}
    custom = str(voice_cfg.get("greeting") or "").strip()
    if custom:
        if "ai" not in custom.lower() and "twin" not in custom.lower():
            return f"{custom} I'm {display_name}'s AI twin."
        return custom
    bio = " ".join(str(data.get("bio") or "").split()).strip()
    if bio and len(bio) <= 110:
        return (
            f"Hey — I'm {display_name}'s AI twin. "
            "Ask me anything, or pick up where we left off."
        )
    return (
        f"Hey, I'm {display_name}'s AI twin — good to meet you. "
        "What's on your mind?"
    )


def _set_provider_tag(stt_obj: Any, provider: str) -> None:
    try:
        stt_obj._parame_provider = provider
    except (AttributeError, TypeError):
        pass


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
    visitor_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Log conversation turns solely via POST /internal/logs (never /api/twin/chat)."""
    if not internal_secret.strip() or not _is_uuid(persona_id) or not message_text.strip():
        return False

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=8.0)
    try:
        body: dict[str, Any] = {
            "persona_id": str(persona_id),
            "channel": channel,
            "session_id": session_id,
            "sender_type": sender_type,
            "message_text": message_text,
            "is_audio": is_audio,
            "audio_url": audio_url,
        }
        if visitor_id:
            body["visitor_id"] = visitor_id
        resp = await http_client.post(
            f"{api_base_url.strip().rstrip('/')}/internal/logs",
            headers={"X-Internal-Secret": internal_secret.strip()},
            json=body,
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
    rag_ms: float | None = None,
    llm_ttft_ms: float | None = None,
    tts_ttfb_ms: float | None = None,
    stt_provider: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Post per-turn latency metrics to POST /internal/latency."""
    if not internal_secret.strip() or not _is_uuid(persona_id):
        return False
    if all(v is None for v in (e2e_ms, stt_ms, rag_ms, llm_ttft_ms, tts_ttfb_ms)):
        return False

    owns = client is None
    http_client = client or httpx.AsyncClient(timeout=8.0)
    payload: dict[str, Any] = {
        "persona_id": str(persona_id),
        "tier": tier,
        "e2e_ms": e2e_ms,
        "stt_ms": stt_ms,
        "rag_ms": rag_ms,
        "llm_ttft_ms": llm_ttft_ms,
        "tts_ttfb_ms": tts_ttfb_ms,
    }
    if stt_provider:
        payload["stt_provider"] = stt_provider
    try:
        resp = await http_client.post(
            f"{api_base_url.strip().rstrip('/')}/internal/latency",
            headers={"X-Internal-Secret": internal_secret.strip()},
            json=payload,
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


def _should_use_cloud_turn_detector() -> bool:
    raw = os.environ.get("USE_CLOUD_TURN_DETECTOR", "auto").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    # auto: only enable when LiveKit Cloud mode + inference credentials are present.
    return LIVEKIT_MODE == "cloud" and _has_livekit_cloud_creds()


def _vad_kwargs() -> dict[str, float]:
    use_turn_detector = _should_use_cloud_turn_detector()
    return {
        "min_speech_duration": 0.12,
        "min_silence_duration": 0.35 if use_turn_detector else 0.45,
        "prefix_padding_duration": 0.30,
        "activation_threshold": 0.62,
        "deactivation_threshold": 0.42,
    }


def _should_use_local_vad(is_streaming_stt: bool) -> bool:
    """Skip CPU-heavy local Silero VAD when Deepgram cloud VAD handles endpointing."""
    raw = os.environ.get("USE_LOCAL_VAD", "auto").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return not is_streaming_stt


def prewarm(proc: JobProcess) -> None:
    """Load Silero VAD only when local VAD is enabled (saves RAM/CPU with Deepgram)."""
    is_streaming = resolve_stt_provider(None) == "deepgram"
    if _should_use_local_vad(is_streaming):
        proc.userdata["vad"] = silero.VAD.load(**_vad_kwargs())


async def entrypoint(ctx: JobContext) -> None:
    """Main LiveKit Agents 1.x voice call entrypoint."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    persona_handle, session_id, visitor_id = parse_dispatch_context(
        ctx.job.metadata,
        default_handle=DEFAULT_PERSONA_HANDLE,
        default_session_id=ctx.room.name,
    )

    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=3.0, read=20.0, write=5.0, pool=3.0),
        limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
    )
    client_closed = False
    pending_tasks: set[asyncio.Task[Any]] = set()

    async def _close_http_client() -> None:
        nonlocal client_closed
        if pending_tasks:
            done_or_pending = list(pending_tasks)
            try:
                await asyncio.wait_for(
                    asyncio.gather(*done_or_pending, return_exceptions=True),
                    timeout=3.0,
                )
            except asyncio.TimeoutError:
                for task in done_or_pending:
                    if not task.done():
                        task.cancel()
        if client_closed:
            return
        client_closed = True
        try:
            await http_client.aclose()
        except Exception:
            logger.debug("Failed to close shared agent HTTP client", exc_info=True)

    ctx.add_shutdown_callback(_close_http_client)

    try:
        persona = await fetch_persona_from_backend(persona_handle, client=http_client)
        persona_id = str(persona.get("id") or "")
        display_name = str(persona.get("display_name") or persona_handle.capitalize())
        instructions = str(persona.get("system_prompt") or DEFAULT_PERSONA_PROMPT)
        voice_cfg = persona.get("voice_config") if isinstance(persona.get("voice_config"), dict) else {}
        voice = str(voice_cfg.get("voice") or DEFAULT_EDGE_VOICE)

        memory_cache: dict[str, dict[str, Any]] = {}
        last_timings: dict[str, float | None] = {
            "rag_ms": None,
            "llm_ttft_ms": None,
            "tts_ttfb_ms": None,
        }

        def _on_brain_timings(timings: dict[str, float]) -> None:
            ttft = extract_brain_ttft_ms(timings)
            if ttft is not None:
                last_timings["llm_ttft_ms"] = ttft
            rag_val = timings.get("rag_ms")
            if isinstance(rag_val, (int, float)) and not isinstance(rag_val, bool):
                last_timings["rag_ms"] = round(float(rag_val), 2)

        def _on_tts_ttfb(ttfb_ms: float) -> None:
            last_timings["tts_ttfb_ms"] = round(ttfb_ms, 2)

        brain_llm = TwinBrainLLM(
            api_base_url=BACKEND_API_URL,
            internal_secret=INTERNAL_API_SECRET,
            persona_handle=persona_handle,
            session_id=session_id,
            visitor_id=visitor_id,
            room=ctx.room,
            client=http_client,
            memory_cache=memory_cache,
            on_timings=_on_brain_timings,
        )
        twin_tts: Any = TwinTTS(
            api_base_url=BACKEND_API_URL,
            persona_handle=persona_handle,
            voice=voice,
            client=http_client,
            on_ttfb=_on_tts_ttfb,
        )
        # Check persona's active voice tier first so DirectFishTTS never overrides a trained clone.
        resolved_tier = await twin_tts.resolve_tier()
        if is_direct_fish_enabled() and resolved_tier in ("fish_api", "t3"):
            fish_ref = str(voice_cfg.get("fish_ref_id") or "").strip() or None
            twin_tts = DirectFishTTS(
                reference_id=fish_ref,
                client=http_client,
                on_ttfb=_on_tts_ttfb,
            )
            logger.info(
                "Using DirectFishTTS model=%s tier=%s (raw 24kHz PCM streaming)",
                twin_tts.model,
                resolved_tier,
            )

        stt = build_stt(persona, display_name)
        stt_provider = str(getattr(stt, "_parame_provider", resolve_stt_provider(persona)))
        is_streaming_stt = stt_provider == "deepgram"

        use_local_vad = _should_use_local_vad(is_streaming_stt)
        session_vad = (ctx.proc.userdata.get("vad") or silero.VAD.load(**_vad_kwargs())) if use_local_vad else None

        speaker_filter = SpeakerLockFilter(mode=os.environ.get("DEFAULT_NOISE_MODE", "auto"))
        turn_handling = _build_shield_turn_handling(
            speaker_filter.mode,
            livekit_mode=LIVEKIT_MODE,
            is_streaming_stt=is_streaming_stt and not use_local_vad,
            has_cloud_creds=_has_livekit_cloud_creds(),
        )
        is_telephony = ctx.room.name.startswith("sip_") or ctx.room.name.startswith("tel_")
        room_input_options = _build_shield_room_input_options(
            is_telephony=is_telephony,
            livekit_mode=LIVEKIT_MODE,
        )

        session = AgentSession(
            vad=session_vad,
            stt=stt,
            llm=brain_llm,
            tts=twin_tts,
            preemptive_generation=True,
            turn_handling=turn_handling,
            aec_warmup_duration=0.6,
        )

        speculative_enabled = os.environ.get("ENABLE_SPECULATIVE_TURNS", "true").strip().lower() in ("1", "true", "yes")
        speculative_ctrl = SpeculativeTurnController() if speculative_enabled else None

        @ctx.room.on("data_received")
        def _on_room_data_received(packet: Any) -> None:
            topic = getattr(packet, "topic", None)
            if topic and topic != "twin.state":
                return
            raw = getattr(packet, "data", b"")
            try:
                msg = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw))
            except Exception:
                return
            if not isinstance(msg, dict):
                return
            msg_type = msg.get("type")
            if msg_type == "noise_mode_set":
                next_mode = normalize_noise_mode(str(msg.get("mode") or "auto"))
                speaker_filter.set_mode(next_mode)
            elif msg_type == "ptt_gate":
                speaker_filter.set_ptt_active(bool(msg.get("active")))
            elif msg_type == "eot_hint" and speculative_ctrl is not None:
                partial = str(msg.get("partial") or "")
                eot_prob = float(msg.get("eot_prob") or 0.0)
                if partial and speculative_ctrl.should_prefetch(partial):
                    asyncio.create_task(
                        http_client.post(
                            f"{BACKEND_API_URL}/internal/brain/prefetch",
                            headers={"X-Internal-Secret": INTERNAL_API_SECRET},
                            json={
                                "persona_handle": persona_handle,
                                "session_id": session_id,
                                "partial_transcript": partial[:600],
                                "visitor_id": visitor_id,
                            },
                        )
                    )
                if partial and speculative_ctrl.should_prestream(partial, eot_prob=eot_prob):
                    speculative_ctrl.mark_prestream_started(partial)
            elif msg_type == "barge_in" and speculative_ctrl is not None:
                flush_event = speculative_ctrl.cancel_on_barge_in()
                asyncio.create_task(brain_llm.publish_state(flush_event))

        logger.info(
            "Voice session started handle=%s stt_provider=%s local_vad=%s tts_tier=%s turn_detector=%s noise_mode=%s",
            persona_handle,
            stt_provider,
            use_local_vad,
            twin_tts.locked_tier,
            turn_handling.get("turn_detection"),
            speaker_filter.mode,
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
            http_client=http_client,
            play_filler=_play_filler,
            announce_fn=_announce,
        )
        tools = build_twin_tools(tool_ctx)

        class _ParaMeTwinAgent(Agent):
            async def on_user_turn_completed(self, turn_ctx: Any, new_message: Any) -> None:
                text = (getattr(new_message, "text_content", None) or "").strip()
                raw_conf = getattr(new_message, "transcript_confidence", None)
                confidence = (
                    float(raw_conf)
                    if isinstance(raw_conf, (int, float))
                    and not isinstance(raw_conf, bool)
                    and 0.0 <= float(raw_conf) <= 1.0
                    else 1.0
                )
                extra = getattr(new_message, "extra", None)
                extra_dict = extra if isinstance(extra, dict) else {}
                speaker_id = extra_dict.get("speaker_id")
                raw_dur = extra_dict.get("duration_s")
                duration_s = (
                    float(raw_dur)
                    if isinstance(raw_dur, (int, float))
                    and not isinstance(raw_dur, bool)
                    and float(raw_dur) >= 0.0
                    else 1.0
                )
                if not speaker_filter.allow_utterance(
                    text=text,
                    speaker_id=str(speaker_id) if speaker_id else None,
                    duration_s=duration_s,
                    confidence=confidence,
                ):
                    logger.debug("Acoustic shield dropped utterance len=%d mode=%s", len(text), speaker_filter.mode)
                    from livekit.agents import StopResponse

                    raise StopResponse()

        agent = _ParaMeTwinAgent(instructions=instructions, tools=tools)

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
                epoch_tracker.start_turn()
                if speculative_ctrl is not None:
                    speculative_ctrl.reset_turn()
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
                        client=http_client,
                    )
                )
            elif item.role == "assistant":
                epoch_tracker.record_spoken(epoch_tracker.active_epoch, text)
                if getattr(item, "interrupted", False) and epoch_tracker.active_epoch > 0:
                    flush_evt, _interrupted = epoch_tracker.interrupt()
                    _spawn(brain_llm.publish_state(flush_evt))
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
                        visitor_id=visitor_id,
                        client=http_client,
                    )
                )
                e2e_ms, stt_ms, llm_ttft_ms, tts_ttfb_ms = merge_turn_timings(
                    item.metrics,
                    last_timings,
                )
                rag_ms = last_timings.get("rag_ms")
                last_timings["rag_ms"] = None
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
                        rag_ms=rag_ms,
                        llm_ttft_ms=llm_ttft_ms,
                        tts_ttfb_ms=tts_ttfb_ms,
                        stt_provider=stt_provider,
                        client=http_client,
                    )
                )

        epoch_tracker = GenerationEpochTracker()

        @session.on("agent_state_changed")
        def _on_agent_state_changed(event: Any) -> None:
            new_state = getattr(event, "new_state", None)
            speaker_filter.set_agent_speaking(new_state == "speaking")

        @session.on("agent_false_interruption")
        def _on_agent_false_interruption(event: Any) -> None:
            logger.debug("Ignored false interruption resumed=%s", getattr(event, "resumed", None))

        await session.start(
            agent=agent,
            room=ctx.room,
            room_input_options=room_input_options,
        )
        await brain_llm.publish_state(
            {
                "type": "provenance_badge",
                "ai_generated": True,
                "watermark_tier": (
                    "audioseal"
                    if getattr(twin_tts, "tier_confirmed", False)
                    and twin_tts.locked_tier in ("t1", "qwen3tts", "kokoro")
                    else "disclosure_only"
                ),
            }
        )
        epoch_tracker.start_turn()
        greeting = build_opening_greeting(persona, display_name)
        epoch_tracker.record_spoken(epoch_tracker.active_epoch, greeting)
        await session.say(
            greeting,
            allow_interruptions=True,
            add_to_chat_ctx=True,
        )
    except BaseException:
        await _close_http_client()
        raise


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
