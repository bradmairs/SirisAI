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

import ast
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
_HOLD_FROM = re.compile(r"\{|```|<\||<function|<tool_call|\b[a-z]+_[a-z_]+\(")


_BETWEEN = re.compile(r"(?:[\s`;,.&\[\]]|\bjson\b|\band\b|\bthen\b|</?(?:function|tool_call)s?>|<\|(?:python_tag|eom_id|eot_id)\|>)*", re.I)
_LEAD = re.compile(r"(?:```(?:json|python)?|<tool_calls?>|<\|python_tag\|>|\[|\s)+$", re.I)
_TAGGED = re.compile(r"<function=([a-z][a-z0-9_]{2,63})>\s*")
_CALLED = re.compile(r"^`*\[?([a-z][a-z0-9_]{2,63})\(([^()]*)\)\]?`*$", re.S)


def _names(tools: list[dict[str, Any]] | None) -> frozenset[str]:
    return frozenset(str((t.get("function") or {}).get("name") or "") for t in tools or []) - {""}


def _object(text: str, at: int) -> tuple[Any, int] | None:
    """The JSON (or Python: True, single quotes) object that starts at `at`, and where it ends."""
    try:
        return json.JSONDecoder().raw_decode(text, at)
    except ValueError:
        pass
    depth, quote, i = 0, "", at
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if not depth:
                try:
                    return ast.literal_eval(re.sub(r"\btrue\b", "True", re.sub(r"\bfalse\b", "False", re.sub(r"\bnull\b", "None", text[at:i + 1])))), i + 1
                except (ValueError, SyntaxError, MemoryError, RecursionError):
                    return None
        i += 1
    return None


def _as_call(data: Any) -> ToolCall | None:
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("function"), dict) and not set(data) - {"function", "type", "id"}:
        data = data["function"]
    elif isinstance(data.get("function"), str) and "name" not in data:
        data = {**{k: v for k, v in data.items() if k != "function"}, "name": data["function"]}
    arguments = data.get("parameters", data.get("arguments", {}))
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return None
    if not _NAME.match(str(data.get("name") or "")) or not isinstance(arguments, dict) or set(data) - {"name", "parameters", "arguments", "type", "id"}:
        return None
    return ToolCall(name=data["name"], arguments=arguments)


def _call_at(text: str, at: int) -> tuple[ToolCall, int] | None:
    if m := _TAGGED.match(text, at):
        found = _object(text, m.end())
        return (ToolCall(name=m.group(1), arguments=found[0]), found[1]) if found and isinstance(found[0], dict) else None
    if text[at:at + 1] != "{":
        return None
    found = _object(text, at)
    call = _as_call(found[0]) if found else None
    return (call, found[1]) if call and found else None


def written_calls(text: str | None, offered: frozenset[str] = frozenset()) -> tuple[str, list[ToolCall]] | None:
    """(the words before them, the calls) when `text` ends in tool calls written out (NEXT_VERSION: more than one, and the
    other ways a small model writes them). With more words after, it's only an example, unless the reply starts with it and
    it names a tool that was offered."""
    if not text:
        return None
    for i, ch in enumerate(text):
        if ch not in "{<" or (first := _call_at(text, i)) is None:
            continue
        calls, end = [first[0]], first[1]
        while (more := _call_at(text, at := _BETWEEN.match(text, end).end())) is not None:   # type: ignore[union-attr]
            calls.append(more[0])
            end = more[1]
        before = _LEAD.sub("", text[:i]).rstrip()
        if text[at:].strip() and not (not before and all(c.name in offered for c in calls)):
            continue
        return before, calls
    if (m := _CALLED.match(text.strip())) and m.group(1) in offered:   # health_sleep_tag(tag="late meal")
        try:
            tree = ast.parse(f"f({re.sub(r'\btrue\b', 'True', re.sub(r'\bfalse\b', 'False', m.group(2)))})", mode="eval").body
            if isinstance(tree, ast.Call) and not tree.args and all(k.arg for k in tree.keywords):
                return "", [ToolCall(name=m.group(1), arguments={str(k.arg): ast.literal_eval(k.value) for k in tree.keywords})]
        except (ValueError, SyntaxError):
            pass
    # 4.27.1: the whole reply is a call with broken JSON ({"name": "get_current_time", "parameters": {"}})
    from app.llm.ollama import repaired_call

    body = text.strip().strip("`").removeprefix("json").strip()
    if (fixed := repaired_call(body)) is not None:
        return "", [ToolCall(name=fixed["name"], arguments=fixed["parameters"])]
    return None


def written_call(text: str | None) -> tuple[str, ToolCall] | None:
    """The first of them."""
    found = written_calls(text)
    return (found[0], found[1][0]) if found else None


GARBLED = "I got that in a tangle, so nothing was done. Say it again?"


def _take_calls(response: LLMResponse, offered: frozenset[str] = frozenset()) -> LLMResponse:
    if response.tool_calls:
        return response
    found = written_calls(response.text, offered)
    if found is None:
        # Something meant as a call that can't be read is never shown or read aloud (NEXT_VERSION).
        if offered and (m := re.search(r"(?:```(?:json)?\s*)?(?:\{\s*[\"'](?:name|function)[\"']\s*:\s*[\"']|<function=|<\|python_tag\|>)\s*([a-z][a-z0-9_]{2,63})", response.text or "")) and m.group(1) in offered:
            logger.warning("The model wrote a call to %s that couldn't be read", m.group(1))
            before = (response.text or "")[:m.start()].rstrip()
            return LLMResponse(text=f"{before} {GARBLED}".strip(), prompt_tokens=response.prompt_tokens, completion_tokens=response.completion_tokens)
        return response
    before, calls = found
    return LLMResponse(text=before or None, tool_calls=calls, prompt_tokens=response.prompt_tokens,
                       completion_tokens=response.completion_tokens)


STOPPED = "(My model stopped there, so that isn't the whole answer. Ask me again and I'll have another go.)"
WORTH_KEEPING = 60   # characters: less than that is no answer


async def _whole_or_so_far(chunks: Any, sent: Callable[[], str], held: list[str]) -> Any:
    """The stream, and when the model stops partway through an answer, what it had said with a line saying so
    (4.126.0). It was thrown away for "my model isn't answering", after it had been on the screen."""
    try:
        async for chunk in chunks:
            yield chunk
    except httpx.TransportError:
        if held or len(sent().strip()) < WORTH_KEEPING:   # half a tool call is nothing to keep
            raise
        logger.warning("The model stopped partway through an answer", exc_info=True)
        yield LLMChunk(response=LLMResponse(text=f"{sent()}\n\n{STOPPED}", tool_calls=[]))


def _may_be_name(text: str, offered: frozenset[str]) -> bool:
    so_far = text.strip("`[ \n\t")
    return not so_far or so_far.startswith("<") or any(n.startswith(so_far) or so_far.startswith(f"{n}(") for n in offered)


async def generate_with_events(
    llm_client: Any, messages: list[dict[str, Any]], on_event: EventCallback | None, **kwargs: Any
) -> LLMResponse:
    stream = getattr(llm_client, "stream_generate", None)
    offered = _names(kwargs.get("tools"))
    if on_event is None or stream is None:
        response = _take_calls(await llm_client.generate(messages, **kwargs), offered)
        if on_event is not None and response.text:
            await on_event({"type": "content", "delta": response.text})
        return response

    final: LLMResponse | None = None
    sent = ""  # what's been shown so far
    held: list[str] = []  # from the first `{` or code fence on: shown only once it's known not to be a call
    head = ""  # the very start, while it could be a tool's name: health_sleep_tag(...) comes in pieces
    async for chunk in _whole_or_so_far(stream(messages, **kwargs), lambda: sent, held):
        if chunk.thinking:
            await on_event({"type": "thinking", "delta": chunk.thinking})
        if chunk.content:
            if held:
                held.append(chunk.content)
            else:
                new = head + chunk.content
                if offered and not sent and _may_be_name(new, offered):
                    head = new
                    if chunk.response is None:
                        continue
                    new = ""
                else:
                    head = ""
                m = _HOLD_FROM.search(new)
                show, rest = (new[: m.start()], new[m.start():]) if m else (new, "")
                if show:
                    sent += show
                    await on_event({"type": "content", "delta": show})
                if rest:
                    held.append(rest)
        if chunk.response is not None:
            final = chunk.response
    final = _take_calls(final if final is not None else LLMResponse(text=(sent + head + "".join(held)) or None), offered)
    shown_text = final.text or ""
    if shown_text.startswith(sent) and len(shown_text) > len(sent):
        await on_event({"type": "content", "delta": shown_text[len(sent):]})
    return final
