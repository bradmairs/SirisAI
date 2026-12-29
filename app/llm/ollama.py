"""Ollama-backed LLM client.

The first (and so far only) concrete `LLMClient`. Nothing outside this
module should import `httpx` for LLM calls or know Ollama's request/response
shape -- that's the point of the interface in `app/llm/base.py`.
"""

import json
import logging
import re
import time
from collections import deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx

from app.llm.base import LLMChunk, LLMClient, LLMResponse, ToolCall
from app.llm.window import fit


# Each switch to a fallback Ollama machine (6.58, shown on SirisAI's health page).
FALLBACKS: deque[dict[str, str]] = deque(maxlen=200)
logger = logging.getLogger(__name__)


# A machine that's off or cut off doesn't refuse, it says nothing: "my model isn't answering" took 90 seconds to
# say. Loading a model is slow too, but that's after it has picked up.
CONNECT_SECONDS = 5.0
# 4.132.0: once it has taken a question and never answered, the next ones in the following minutes aren't given as
# long: with the graphics card stuck, every question cost another minute or more. A long wait is allowed again after that,
# since a big model can be slow to load.
STUCK_FOR = 300.0
STUCK_SECONDS = 20.0


def _retryable(exc: Exception) -> bool:
    """Worth trying the next Ollama machine: it's unreachable, timed out, or
    broke (5xx). A 4xx (an unknown model, a bad request) would fail there too."""
    if isinstance(exc, httpx.TransportError):
        return True
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500



_BROKEN_CALL = re.compile(r'^\{\s*"name"\s*:\s*"([a-z][a-z0-9_]{1,63})"\s*(?:,\s*"(?:parameters|arguments)"\s*:\s*(.*))?\}$', re.S)


def repaired_call(body: str) -> dict[str, Any] | None:
    """A written tool call with broken JSON (4.27.1): on 23 Nov 2026 the day-of-the-week question came back as
    `{"name": "get_current_time", "parameters": {"}}`, which isn't JSON, so it became the answer. The name is
    kept; arguments that still parse are kept, and garbled ones of a few characters are taken as none. Longer
    garbled arguments aren't guessed at."""
    m = _BROKEN_CALL.match(body.strip())
    if not m:
        return None
    raw = (m.group(2) or "").strip()
    if not raw:
        return {"name": m.group(1), "parameters": {}}
    try:
        args = json.loads(raw)
    except ValueError:
        args = {} if len(raw) <= 6 else None
    return {"name": m.group(1), "parameters": args} if isinstance(args, dict) else None


def _without_role(text: str | None) -> str | None:
    """4.48: llama3.1 sometimes starts a reply with its own role name ("assistant\n\nThe weather ...")."""
    while text and (m := _ROLE.match(text)):   # it's been seen twice in a row
        text = text[m.end():]
    return text


# On a line of its own, before a colon, or run into the capital its answer starts with. "Assistant managers are..." is an answer.
_ROLE = re.compile(r"^\s*(?:<\|start_header_id\|>\s*)?(?:[Aa]ssistant(?:\s*<\|end_header_id\|>|\s*\n|\s*:|\s*$)|assistant\s*(?=[A-Z\"'\u201c{`]|\d))\s*")
_MAY_BE_ROLE = 40


def _still_opening(text: str) -> bool:
    """Whether what has arrived so far could yet turn out to be the role name (NEXT_VERSION): it comes in pieces, and was read aloud."""
    so_far = text.strip().lower()
    return len(text) < _MAY_BE_ROLE and ("assistant".startswith(so_far) or "<|start_header_id|>".startswith(so_far) or so_far.startswith("<|start_header_id|>") and "<|end_header_id|>" not in so_far
                                         or text.lstrip().startswith("assistant") and not text.strip()[9:])


def text_tool_call(text: str | None, tools: list[dict[str, Any]] | None) -> ToolCall | None:
    """A tool call the model wrote as its answer instead of making it (6.05).
    llama3.1 sometimes replies with just `{"name": "weather_current",
    "parameters": {}}` as text, which was then shown or spoken as the answer
    (found by the nightly self-test). Taken as a call only when the whole
    reply is that one JSON object (code fences allowed) naming a tool that
    was offered this turn; anything else stays text."""
    if not text or not tools:
        return None
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    if not (body.startswith("{") and body.endswith("}")):
        return None
    offered = {(t.get("function") or {}).get("name") for t in tools}
    try:
        data = json.loads(body)
    except ValueError:
        data = repaired_call(body)
        if data is None:
            return None
    arguments = data.get("parameters", data.get("arguments", {})) if isinstance(data, dict) else None
    if not isinstance(data, dict) or data.get("name") not in offered or not isinstance(arguments, dict) \
            or set(data) - {"name", "parameters", "arguments", "type"}:
        return None
    return ToolCall(name=data["name"], arguments=arguments)



class ModelStopped(httpx.RemoteProtocolError):
    """It ran out of memory, say, or was unloaded, partway. Like a dropped connection: another machine may do it."""


class OllamaClient(LLMClient):
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
        keep_alive: str | None = None,
        think: bool | None = None,
        fallback_base_urls: list[str] | None = None,
        num_ctx: int | None = None,
    ) -> None:
        self.model = model
        # 7.6: the context window. Ollama's default (2-4k tokens) is smaller than ~20 tool
        # specs plus the personality and context, and it drops the *oldest* tokens first --
        # the instructions. None/0 leaves Ollama's default.
        self.num_ctx = num_ctx or None
        # 4.69: what the server uses when we don't ask (app/upkeep/model_server.py), so calls are cut to fit either way.
        self.window: int | None = None
        # How long Ollama keeps the model in memory after a call (4.6).
        # Ollama's own default is 5 minutes, after which the next question
        # waits seconds while the model loads again.
        self.keep_alive = keep_alive or None
        # Reasoning models (gemma4, qwen3.5) think before every answer unless
        # told not to: measured 1.9 s against 0.09 s for a one-line reply.
        # None leaves the model's default.
        self.think = think
        # The first address is tried first; the rest only when it's down or
        # broken (5.8: a second AI machine, either way round).
        urls = [base_url, *(fallback_base_urls or [])]
        self._clients = [
            httpx.AsyncClient(base_url=u.rstrip("/"), timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_SECONDS)), transport=transport)
            for u in dict.fromkeys(u for u in urls if u)
        ]
        self._client = self._clients[0]
        self._timeout = timeout
        self._stuck: dict[int, float] = {}

    def _limits(self, i: int) -> httpx.Timeout:
        seconds = min(self._timeout, STUCK_SECONDS) if time.monotonic() - self._stuck.get(i, -STUCK_FOR) < STUCK_FOR else self._timeout
        return httpx.Timeout(seconds, connect=min(seconds, CONNECT_SECONDS))

    def _went(self, i: int, exc: Exception | None) -> None:
        """Whether that one answered. A short wait that runs out doesn't start the five minutes again."""
        if exc is None:
            self._stuck.pop(i, None)
        elif isinstance(exc, httpx.ReadTimeout) and time.monotonic() - self._stuck.get(i, -STUCK_FOR) >= STUCK_FOR:
            self._stuck[i] = time.monotonic()

    async def generate(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: object,
    ) -> LLMResponse:
        messages = fit(messages, tools, self.num_ctx or self.window)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            **self._keep(),
            **kwargs,
        }
        if tools:
            payload["tools"] = tools

        body = None
        for i, client in enumerate(self._clients):
            try:
                response = await client.post("/api/chat", json=payload, timeout=self._limits(i))
                response.raise_for_status()
                body = response.json()
                self._went(i, None)
                break
            except Exception as exc:
                self._went(i, exc)
                if i == len(self._clients) - 1 or not _retryable(exc):
                    raise
                logger.warning("Ollama at %s failed (%s); trying %s", client.base_url, exc, self._clients[i + 1].base_url)
                FALLBACKS.append({"at": datetime.now(UTC).isoformat(), "from": str(client.base_url), "to": str(self._clients[i + 1].base_url),
                                  "why": f"{type(exc).__name__}: {exc}"[:160]})  # 6.58: for the health page
        assert body is not None
        message = body["message"]

        tool_calls = [
            ToolCall(name=call["function"]["name"], arguments=call["function"].get("arguments") or {})
            for call in message.get("tool_calls") or []
        ]
        text = _without_role(message.get("content")) or None
        if not tool_calls and (written := text_tool_call(text, tools)) is not None:
            tool_calls, text = [written], None
        # Token usage (milestone 47): Ollama reports these on a non-streamed
        # /api/chat response as prompt_eval_count/eval_count -- absent (not
        # zero) if the backend didn't include them, which LLMResponse's
        # Optional fields distinguish from "used zero tokens".
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            prompt_tokens=body.get("prompt_eval_count"),
            completion_tokens=body.get("eval_count"),
        )

    async def stream_generate(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        **kwargs: object,
    ) -> AsyncIterator[LLMChunk]:
        """Streamed /api/chat: Ollama sends newline-delimited JSON, each
        line a small `message` delta -- `thinking` (the model's reasoning,
        for models that emit it) and/or `content` (the answer) -- with tool
        calls arriving whole on whichever line the model finishes one, and
        token counts on the final `done` line."""
        messages = fit(messages, tools, self.num_ctx or self.window)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            **self._keep(),
            **kwargs,
        }
        if tools:
            payload["tools"] = tools

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        prompt_tokens: int | None = None
        completion_tokens: int | None = None

        for i, client in enumerate(self._clients):
            started = finished = False
            opening: str | None = ""   # the first few letters, until they can't be the model's own role name
            named = False
            try:
                async with client.stream("POST", "/api/chat", json=payload, timeout=self._limits(i)) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        body = json.loads(line)
                        self._went(i, None)
                        if body.get("error"):   # 4.125.0: it says so in the middle, with the 200 already sent
                            raise ModelStopped(f"The model stopped: {str(body['error'])[:200]}")
                        message = body.get("message") or {}
                        thinking = message.get("thinking") or ""
                        content = message.get("content") or ""
                        for call in message.get("tool_calls") or []:
                            started = True
                            tool_calls.append(
                                ToolCall(name=call["function"]["name"], arguments=call["function"].get("arguments") or {})
                            )
                        if content:
                            started = True
                            text_parts.append(content)
                            if opening is not None:
                                opening += content
                                if _still_opening(opening):
                                    content = ""
                                else:
                                    content = _without_role(opening) or ""
                                    if named or content != opening:
                                        named, content = True, content.lstrip()
                                    opening = None if content else ""   # only the name so far: what comes next may be it again
                        if thinking or content:
                            started = True
                            yield LLMChunk(thinking=thinking, content=content)
                        if body.get("done"):
                            finished = True
                            prompt_tokens = body.get("prompt_eval_count")
                            completion_tokens = body.get("eval_count")
                if not finished and not tool_calls:   # it ends with "done" when it's whole
                    raise ModelStopped("The model stopped partway." if started else "The model stopped before it said anything.")
                break
            except Exception as exc:
                self._went(i, exc)
                # Switch machines only before anything was said: never half an answer from each.
                if started or i == len(self._clients) - 1 or not _retryable(exc):
                    raise
                logger.warning("Ollama at %s failed (%s); trying %s", client.base_url, exc, self._clients[i + 1].base_url)

        if opening and (rest := _without_role(opening)):   # an answer as short as "As"
            yield LLMChunk(content=rest.lstrip() if named else rest)
        text = _without_role("".join(text_parts)) or None
        if not tool_calls and (written := text_tool_call(text, tools)) is not None:
            tool_calls, text = [written], None
        yield LLMChunk(
            response=LLMResponse(
                text=text,
                tool_calls=tool_calls,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        )

    def _keep(self) -> dict[str, Any]:
        out: dict[str, Any] = {"keep_alive": self.keep_alive} if self.keep_alive else {}
        if self.think is not None:
            out["think"] = self.think
        if self.num_ctx:
            out["options"] = {"num_ctx": self.num_ctx}
        return out

    async def warm(self) -> None:
        """Load the model (or keep it loaded) without generating anything:
        Ollama treats a /api/generate with no prompt as a preload."""
        keep: dict[str, Any] = {"keep_alive": self.keep_alive} if self.keep_alive else {}
        if self.num_ctx:   # the same window as real calls, or Ollama reloads the model for each
            keep["options"] = {"num_ctx": self.num_ctx}
        response = await self._client.post("/api/generate", json={"model": self.model, **keep})
        response.raise_for_status()

    async def aclose(self) -> None:
        for client in self._clients:
            await client.aclose()
