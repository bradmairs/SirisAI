"""One place that turns "call the model, and report progress as it goes" into
a plain awaitable, shared by Cortex and Planner so neither has to know how
streaming works.

With no `on_event` this is exactly `llm_client.generate(...)`. With one, the
model's reasoning and answer text are forwarded to it as they arrive
(`{"type": "thinking" | "content", "delta": str}`), and the fully assembled
LLMResponse is still returned at the end, so callers' logic is identical
either way. A client with no `stream_generate` (a test fake, a backend that
can't stream) just falls back to generate().

**Tool calls written as text (6.7).** Smaller models sometimes write a tool
call into their answer instead of making it: the whole reply
(`{"name": "brain_get_note", "parameters": {...}}`), or after a sentence
("Let me try filtering again. {"name": ...}"). Streamed, that JSON reached
the chat and the voice before anything could tell it was a call. Now, once
the streamed answer reaches a `{` or a code fence, the rest is held back
until the reply is complete. If it ends in a tool call, the call is taken
out of the text and returned as a real tool call (whatever tool it names;
an unknown one fails like any failed tool, and the model answers), and only
the words before it are shown. Otherwise the held text is sent as usual.
"""

import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.llm.base import LLMChunk, LLMResponse, ToolCall

logger = logging.getLogger(__name__)

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]
_NAME = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_HOLD_FROM = re.compile(r"\{|```")


def written_call(text: str | None) -> tuple[str, ToolCall] | None:
    """(the words before it, the call) when `text` ends in a tool call written as JSON."""
    if not text or "{" not in text:
        return None
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            data, end = decoder.raw_decode(text, i)
        except ValueError:
            continue
        if not isinstance(data, dict) or not _NAME.match(str(data.get("name") or "")):
            continue
        arguments = data.get("parameters", data.get("arguments", {}))
        if not isinstance(arguments, dict) or set(data) - {"name", "parameters", "arguments", "type"}:
            continue
        if text[end:].strip(" \n\t`.") != "":
            continue  # more answer after it: it's an example, not a call
        before = re.sub(r"```(?:json)?\s*$", "", text[:i]).rstrip()
        return before, ToolCall(name=data["name"], arguments=arguments)
    # 4.27.1: the whole reply is a call with broken JSON ({"name": "get_current_time", "parameters": {"}})
    from app.llm.ollama import repaired_call

    body = text.strip().strip("`").removeprefix("json").strip()
    if (fixed := repaired_call(body)) is not None:
        return "", ToolCall(name=fixed["name"], arguments=fixed["parameters"])
    return None


def _take_calls(response: LLMResponse) -> LLMResponse:
    if response.tool_calls:
        return response
    found = written_call(response.text)
    if found is None:
        return response
    before, call = found
    return LLMResponse(text=before or None, tool_calls=[call], prompt_tokens=response.prompt_tokens,
                       completion_tokens=response.completion_tokens)


STOPPED = "(My model stopped there, so that isn't the whole answer. Ask me again and I'll have another go.)"
WORTH_KEEPING = 60   # characters: less than that is no answer


async def _whole_or_so_far(chunks: Any, sent: Callable[[], str], held: list[str]) -> Any:
    """The stream, and when the model stops partway through an answer, what it had said with a line saying so
    (NEXT_VERSION). It was thrown away for "my model isn't answering", after it had been on the screen."""
    try:
        async for chunk in chunks:
            yield chunk
    except httpx.TransportError:
        if held or len(sent().strip()) < WORTH_KEEPING:   # half a tool call is nothing to keep
            raise
        logger.warning("The model stopped partway through an answer", exc_info=True)
        yield LLMChunk(response=LLMResponse(text=f"{sent()}\n\n{STOPPED}", tool_calls=[]))


async def generate_with_events(
    llm_client: Any, messages: list[dict[str, Any]], on_event: EventCallback | None, **kwargs: Any
) -> LLMResponse:
    stream = getattr(llm_client, "stream_generate", None)
    if on_event is None or stream is None:
        response = _take_calls(await llm_client.generate(messages, **kwargs))
        if on_event is not None and response.text:
            await on_event({"type": "content", "delta": response.text})
        return response

    final: LLMResponse | None = None
    sent = ""  # what's been shown so far
    held: list[str] = []  # from the first `{` or code fence on: shown only once it's known not to be a call
    async for chunk in _whole_or_so_far(stream(messages, **kwargs), lambda: sent, held):
        if chunk.thinking:
            await on_event({"type": "thinking", "delta": chunk.thinking})
        if chunk.content:
            if held:
                held.append(chunk.content)
            else:
                m = _HOLD_FROM.search(chunk.content)
                show, rest = (chunk.content[: m.start()], chunk.content[m.start():]) if m else (chunk.content, "")
                if show:
                    sent += show
                    await on_event({"type": "content", "delta": show})
                if rest:
                    held.append(rest)
        if chunk.response is not None:
            final = chunk.response
    final = _take_calls(final if final is not None else LLMResponse(text=(sent + "".join(held)) or None))
    shown_text = final.text or ""
    if shown_text.startswith(sent) and len(shown_text) > len(sent):
        await on_event({"type": "content", "delta": shown_text[len(sent):]})
    return final
