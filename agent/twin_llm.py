"""LiveKit Agents 1.x LLM adapter streaming additive NDJSON v2 from /internal/brain/stream."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from livekit import rtc
from livekit.agents import APIConnectionError, APIStatusError, llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, APIConnectOptions, NotGivenOr

logger = logging.getLogger(__name__)

TWIN_STATE_TOPIC = "twin.state"
_MAX_TAG_BUFFER = 64
_MOOD_TAG_RE = re.compile(
    r"\[MOOD:\s*[^\]]*\]|<mood\b[^>]*/?>|</mood\s*>",
    re.IGNORECASE,
)

PublishDataFn = Callable[[dict[str, Any]], Awaitable[None]]


class _MoodTagStripper:
    """Strips stray [MOOD: ...] and <mood ...>...</mood> tags across streaming chunks."""

    def __init__(self) -> None:
        self._buf = ""

    def push(self, chunk: str) -> str:
        if not chunk:
            return ""
        text = self._buf + chunk
        self._buf = ""

        tail_idx = max(text.rfind("<"), text.rfind("["))
        if tail_idx != -1:
            tail = text[tail_idx:]
            if (
                len(tail) <= _MAX_TAG_BUFFER
                and (
                    (tail.startswith("[") and "]" not in tail)
                    or (tail.startswith("<") and ">" not in tail)
                )
            ):
                lower_tail = tail.lower()
                if (
                    "[mood:".startswith(lower_tail)
                    or lower_tail.startswith("[mood:")
                    or "<mood".startswith(lower_tail)
                    or lower_tail.startswith("<mood")
                    or "</mood".startswith(lower_tail)
                    or lower_tail.startswith("</mood")
                ):
                    self._buf = tail
                    text = text[:tail_idx]

        return _MOOD_TAG_RE.sub("", text)

    def flush(self) -> str:
        if not self._buf:
            return ""
        cleaned = _MOOD_TAG_RE.sub("", self._buf)
        self._buf = ""
        return cleaned


def _serialize_tool(tool: Any) -> dict[str, Any] | None:
    """Serialize LiveKit @function_tool objects into JSON schemas for /internal/brain/stream."""
    if isinstance(tool, dict):
        return tool
    info = getattr(tool, "info", None)
    if info is not None and getattr(info, "name", None):
        schema: dict[str, Any] = {
            "name": str(info.name),
            "description": str(getattr(info, "description", "") or ""),
        }
        raw_schema = getattr(info, "raw_schema", None)
        if isinstance(raw_schema, dict):
            schema["parameters"] = raw_schema.get("parameters", raw_schema)
        else:
            try:
                built = llm.utils.build_legacy_openai_schema(tool)
                fn = built.get("function", {}) if isinstance(built, dict) else {}
                if fn.get("parameters"):
                    schema["parameters"] = fn["parameters"]
            except Exception:
                pass
        return schema
    name = getattr(tool, "__name__", None)
    if isinstance(name, str) and name.strip():
        return {"name": name.strip(), "description": str(getattr(tool, "__doc__", "") or "").strip()}
    return None


def _extract_history_and_message(chat_ctx: llm.ChatContext) -> tuple[list[dict[str, str]], str]:
    """Extract prior conversation history and the latest user message from ChatContext."""
    history, message, _tool_results = _extract_history_and_tool_results(chat_ctx)
    return history, message


def _extract_history_and_tool_results(
    chat_ctx: llm.ChatContext,
) -> tuple[list[dict[str, str]], str, list[dict[str, Any]]]:
    """Extract history, latest user prompt, and any function_call / function_call_output items."""
    items: list[dict[str, str]] = []
    tool_results: list[dict[str, Any]] = []
    call_names: dict[str, str] = {}

    raw_items = getattr(chat_ctx, "items", None)
    if raw_items is not None:
        for item in raw_items:
            item_type = getattr(item, "type", None)
            if item_type == "function_call":
                cid = str(getattr(item, "call_id", "") or "")
                cname = str(getattr(item, "name", "") or "")
                if cid and cname:
                    call_names[cid] = cname
                continue
            if item_type == "function_call_output":
                cid = str(getattr(item, "call_id", "") or "")
                output = getattr(item, "output", "")
                tool_results.append(
                    {
                        "call_id": cid,
                        "name": str(getattr(item, "name", "") or call_names.get(cid, "")),
                        "output": str(output) if not isinstance(output, (dict, list)) else output,
                        "is_error": bool(getattr(item, "is_error", False)),
                    }
                )
                continue
            role = getattr(item, "role", None)
            if role not in ("user", "assistant"):
                continue
            text = getattr(item, "text_content", None)
            if not text:
                continue
            cleaned = text.strip()
            if cleaned:
                items.append({"role": str(role), "content": cleaned})
    else:
        for msg in chat_ctx.messages():
            role = getattr(msg, "role", None)
            if role not in ("user", "assistant"):
                continue
            text = getattr(msg, "text_content", None)
            if not text:
                continue
            cleaned = text.strip()
            if cleaned:
                items.append({"role": str(role), "content": cleaned})

    if not items:
        return [], "", tool_results

    last_user_idx = None
    for idx in range(len(items) - 1, -1, -1):
        if items[idx]["role"] == "user":
            last_user_idx = idx
            break
    if last_user_idx is None:
        return items, "", tool_results

    return items[:last_user_idx], items[last_user_idx]["content"], tool_results


async def _publish_to_room(
    room: rtc.Room | None,
    payload: dict[str, Any],
    *,
    topic: str = TWIN_STATE_TOPIC,
) -> None:
    if room is None:
        return
    participant = getattr(room, "local_participant", None)
    if participant is None:
        return
    try:
        encoded = json.dumps(payload).encode("utf-8")
        await participant.publish_data(encoded, reliable=True, topic=topic)
    except Exception:
        logger.warning("Failed to publish %s event on topic %s", payload.get("type"), topic, exc_info=True)


class TwinBrainLLM(llm.LLM):
    """LLM adapter that streams tokens, moods, memories, and tool calls from /internal/brain/stream."""

    def __init__(
        self,
        *,
        api_base_url: str,
        internal_secret: str,
        persona_handle: str,
        session_id: str,
        room: rtc.Room | None = None,
        client: httpx.AsyncClient | None = None,
        memory_cache: dict[str, dict[str, Any]] | None = None,
        channel: str = "voice",
        on_timings: Callable[[dict[str, float]], None] | None = None,
        on_mood: Callable[[dict[str, Any]], None] | None = None,
        on_memory: Callable[[dict[str, Any]], None] | None = None,
        on_meta: Callable[[dict[str, Any]], None] | None = None,
        publish_data_fn: PublishDataFn | None = None,
        length_mode: str = "auto",
        privacy_tier: str = "public",
        visitor_id: str | None = None,
    ) -> None:
        super().__init__()
        self._api_base_url = api_base_url.strip().rstrip("/")
        self._internal_secret = internal_secret.strip()
        self._persona_handle = persona_handle.strip().lower()
        self._session_id = session_id
        self._visitor_id = visitor_id.strip()[:64] if visitor_id else None
        self._room = room
        self._client = client
        self._memory_cache = memory_cache if memory_cache is not None else {}
        self._channel = channel
        self._on_timings = on_timings
        self._on_mood = on_mood
        self._on_memory = on_memory
        self._on_meta = on_meta
        self._publish_data_fn = publish_data_fn
        self._length_mode = length_mode
        self._privacy_tier = privacy_tier

    @property
    def model(self) -> str:
        return "twin-brain"

    @property
    def provider(self) -> str:
        return "parame-backend"

    @property
    def memory_cache(self) -> dict[str, dict[str, Any]]:
        return self._memory_cache

    async def publish_state(self, event: dict[str, Any]) -> None:
        if self._publish_data_fn is not None:
            await self._publish_data_fn(event)
            return
        await _publish_to_room(self._room, event, topic=TWIN_STATE_TOPIC)

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
        tool_choice: NotGivenOr[llm.ToolChoice] = NOT_GIVEN,
        extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN,
    ) -> TwinBrainLLMStream:
        return TwinBrainLLMStream(
            self,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )


class TwinBrainLLMStream(llm.LLMStream):
    """Streaming NDJSON parser converting backend events into ChatChunks, ToolCalls, and twin.state events."""

    def __init__(
        self,
        brain_llm: TwinBrainLLM,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(brain_llm, chat_ctx=chat_ctx, tools=tools, conn_options=conn_options)
        self._brain_llm = brain_llm

    async def _run(self) -> None:
        history, user_message, tool_results = _extract_history_and_tool_results(self._chat_ctx)
        if not user_message:
            return

        url = f"{self._brain_llm._api_base_url}/internal/brain/stream"
        headers = {
            "X-Internal-Secret": self._brain_llm._internal_secret,
            "Accept": "application/x-ndjson",
        }
        payload: dict[str, Any] = {
            "persona_handle": self._brain_llm._persona_handle,
            "message": user_message,
            "history": history,
            "channel": self._brain_llm._channel,
            "session_id": self._brain_llm._session_id,
        }
        if self._brain_llm._visitor_id:
            payload["visitor_id"] = self._brain_llm._visitor_id
        if self._brain_llm._length_mode != "auto":
            payload["length_mode"] = self._brain_llm._length_mode
        if self._brain_llm._privacy_tier != "public":
            payload["privacy_tier"] = self._brain_llm._privacy_tier
        serialized_tools = [
            s for s in (_serialize_tool(t) for t in self._tools) if s is not None
        ]
        if serialized_tools:
            payload["tools"] = serialized_tools
        if tool_results:
            payload["tool_results"] = tool_results

        owns_client = self._brain_llm._client is None
        client = self._brain_llm._client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=self._conn_options.timeout, write=5.0, pool=5.0)
        )
        chunk_id = f"twin-{uuid.uuid4().hex[:12]}"
        stripper = _MoodTagStripper()

        try:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="replace")[:200]
                    raise APIStatusError(
                        f"Brain stream failed with HTTP {resp.status_code}",
                        status_code=resp.status_code,
                        body=body,
                    )

                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning("Skipping malformed NDJSON line from brain stream")
                        continue
                    if not isinstance(event, dict):
                        continue

                    event_type = event.get("type")
                    if event_type == "token":
                        raw_token = str(event.get("t", ""))
                        clean = stripper.push(raw_token)
                        if clean:
                            self._event_ch.send_nowait(
                                llm.ChatChunk(
                                    id=chunk_id,
                                    delta=llm.ChoiceDelta(role="assistant", content=clean),
                                )
                            )
                    elif event_type == "tool_call":
                        call_id = str(event.get("call_id") or f"tc_{uuid.uuid4().hex[:10]}")
                        name = str(event.get("name") or "").strip()
                        raw_args = event.get("arguments", {})
                        args_json = raw_args if isinstance(raw_args, str) else json.dumps(raw_args)
                        if name:
                            self._event_ch.send_nowait(
                                llm.ChatChunk(
                                    id=chunk_id,
                                    delta=llm.ChoiceDelta(
                                        role="assistant",
                                        tool_calls=[
                                            llm.FunctionToolCall(
                                                call_id=call_id,
                                                name=name,
                                                arguments=args_json,
                                            )
                                        ],
                                    ),
                                )
                            )
                    elif event_type == "card":
                        await self._brain_llm.publish_state(
                            {
                                "type": "show_card",
                                "card_id": event.get("card_id"),
                                "card_type": event.get("card_type"),
                                "payload": event.get("payload", {}),
                                "glance_deg": event.get("glance_deg", 12),
                            }
                        )
                    elif event_type == "scene":
                        await self._brain_llm.publish_state(
                            {
                                "type": "scene_switch",
                                "scene_id": event.get("scene_id"),
                                "transition_ms": event.get("transition_ms", 1200),
                            }
                        )
                    elif event_type == "meta":
                        if self._brain_llm._on_meta is not None:
                            self._brain_llm._on_meta(event)
                    elif event_type == "mood":
                        mood_evt = {
                            "type": "mood",
                            "mood": event.get("mood", "neutral"),
                            "intensity": event.get("intensity", 0.6),
                        }
                        if self._brain_llm._on_mood is not None:
                            self._brain_llm._on_mood(mood_evt)
                        await self._brain_llm.publish_state(mood_evt)
                    elif event_type == "memory":
                        mem_id = str(event.get("id", "")).strip()
                        mem_evt = {
                            "type": "memory",
                            "id": mem_id,
                            "image_url": event.get("image_url"),
                            "caption": event.get("caption", ""),
                            "date": event.get("date"),
                        }
                        if mem_id:
                            self._brain_llm._memory_cache[mem_id] = mem_evt
                        if self._brain_llm._on_memory is not None:
                            self._brain_llm._on_memory(mem_evt)
                        await self._brain_llm.publish_state(mem_evt)
                    elif event_type == "done":
                        timings = event.get("timings_ms")
                        if isinstance(timings, dict) and self._brain_llm._on_timings is not None:
                            self._brain_llm._on_timings(
                                {
                                    str(k): float(v)
                                    for k, v in timings.items()
                                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                                }
                            )
                    elif event_type == "error":
                        detail = str(event.get("detail") or "Brain stream failed.")
                        raise APIConnectionError(detail)

            tail = stripper.flush()
            if tail:
                self._event_ch.send_nowait(
                    llm.ChatChunk(
                        id=chunk_id,
                        delta=llm.ChoiceDelta(role="assistant", content=tail),
                    )
                )
        except (APIConnectionError, APIStatusError):
            raise
        except httpx.HTTPError as exc:
            raise APIConnectionError(f"Brain stream request error: {type(exc).__name__}") from exc
        finally:
            if owns_client:
                await client.aclose()
