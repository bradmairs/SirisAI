"""Fit a call to what the model can read at once (4.69).

Ollama doesn't refuse a conversation that's too long for the model's context: it quietly drops the oldest messages until
it fits, keeping only the system messages and the very last one. After a lookup the last one is the tool's result, so a
big result could push out the question it was for, and the conversation before it: the answer was then about the wrong
thing, or had lost the thread. The limits on the conversation (app/cortex/history.py) are in characters and don't know
the model's context, the tools offered or how big a new result is.

`fit` decides what goes instead, least useful first: new results are cut to their share, then older results, then the
oldest exchanges, then the new results further. The question, the instructions and the newest messages always stay.
"""

from __future__ import annotations

import json
from typing import Any

CHARS_PER_TOKEN = 3.6   # llama3.1 measured 4.5 on tool specs and about 4 on plain words; a little under, to be safe
ANSWER_TOKENS = 800     # the context holds the reply too
MIN_RESULT_CHARS = 600
OLD_RESULT_CHARS = 300


def tokens(value: Any) -> int:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _size(m: dict[str, Any]) -> int:
    return tokens(str(m.get("content") or "")) + (tokens(m["tool_calls"]) if m.get("tool_calls") else 0) + 5


def _cut(m: dict[str, Any], chars: int) -> dict[str, Any]:
    text = str(m.get("content") or "")
    if len(text) <= chars:
        return m
    return {**m, "content": f"{text[:chars]} ... (cut short: {len(text) - chars} more characters didn't fit, so this may not be all of it)"}


def fit(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, window: int | None) -> list[dict[str, Any]]:
    """`messages`, cut to leave room for the tools and an answer in `window` tokens. Unchanged when they fit."""
    if not window:
        return messages
    room = max(window - ANSWER_TOKENS - (tokens(tools) if tools else 0), window // 4)
    if sum(map(_size, messages)) <= room:
        return messages
    out = list(messages)

    def over() -> int:
        return sum(map(_size, out)) - room

    asked = max((i for i, m in enumerate(out) if m.get("role") == "user"), default=0)
    new = [i for i, m in enumerate(out) if m.get("role") == "tool" and i > asked]
    old = [i for i, m in enumerate(out) if m.get("role") == "tool" and i < asked]

    def cut_new(share: float) -> None:
        for i in new:
            out[i] = _cut(out[i], max(MIN_RESULT_CHARS, int(room * share * CHARS_PER_TOKEN / len(new))))

    if new:
        cut_new(0.6)
    for i in old:
        if over() <= 0:
            return out
        out[i] = _cut(out[i], OLD_RESULT_CHARS)
    # The oldest exchange, whole (a question, its lookups and its answer), until it fits.
    while over() > 0:
        users = [i for i, m in enumerate(out) if m.get("role") == "user"]
        if len(users) < 2:
            break
        out = [m for i, m in enumerate(out) if m.get("role") == "system" or i >= users[1]]
    if over() > 0:
        asked = max((i for i, m in enumerate(out) if m.get("role") == "user"), default=0)
        new = [i for i, m in enumerate(out) if m.get("role") == "tool" and i > asked]
        if new:
            left = room - sum(_size(m) for i, m in enumerate(out) if i not in new)
            cut_new(max(left, 0) / room * 0.9)
    return out
