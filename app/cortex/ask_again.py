"""A question the model couldn't answer, answered when it's back (4.132.0).

While the model is down, "My model isn't answering right now" was the end of it: you had to remember to ask again. For a
question, SirisAI now offers to answer it later. It's kept for three hours. Once the model answers again the question is
asked in a conversation of its own, with nothing but reading allowed, and the answer is sent to your phone, put in the
feed, and added to the conversation it was asked in.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)
KEY = "model:asked"
KEEP = timedelta(hours=3)
MOST = 5
TRIES = 3
PROBE_SECONDS = 30
ANSWER_SECONDS = 180


def waiting(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(KEY) or [])


def can(siris: "SirisAI", conversation_id: str, question: str) -> bool:
    """Whether it's one to offer: a question that stands by itself, from someone who may be told on the phone."""
    from app.core import guest
    from app.core.user_context import get_turn_role
    from app.cortex.guards import is_question

    if siris.tools.get("answer_when_back") is None or not siris.settings.quick_commands or get_turn_role() != "adult" or guest.is_on(siris):
        return False
    if conversation_id.startswith(("self-test", "eval-", "asked-again")) or not is_question(question) or not 4 <= len(question.split()) <= 60:
        return False
    return len(waiting(siris)) < MOST


def add(siris: "SirisAI", question: str, conversation_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    from app.core.user_context import get_current_user_id
    from app.cortex import later

    now, question = now or datetime.now(UTC), " ".join(str(question).split())[:500]
    if not question:
        raise ValueError("Say what to answer once the model is back.")
    with later._lock:  # noqa: SLF001
        items = [e for e in waiting(siris) if e["what"].lower() != question.lower() or e.get("user") != get_current_user_id()]
        if len(items) >= MOST:
            raise ValueError(f"There are already {MOST} questions waiting for the model.")
        entry = {"id": (siris.state.get(f"{later.KEY}:last") or 0) + 1, "what": question, "asked": now.isoformat(), "user": get_current_user_id(), "in": conversation_id, "tries": 0, "after": _before(siris, conversation_id, question)}
        siris.state.set(f"{later.KEY}:last", entry["id"])
        siris.state.set(KEY, [*items, entry])
    return {"id": entry["id"], "question": question, "message": "Okay, I'll answer that when my model is back, if that's within three hours, and send it to you."}


# "What about tomorrow?", "is it any good?": it means nothing without what came before it.
_LEANS = re.compile(r"^(?:and|but|so|or|also|then|what about|how about|why(?: not)?\b.{0,12}$)|\b(?:it|its|that|this|them|they|their|those|these|he|she|him|her|his|the (?:first|second|third|last|other|next) one|ones?)\b", re.I)


def _before(siris: "SirisAI", conversation_id: str | None, question: str) -> list[list[str]]:
    """The two messages before a question that leans on them, to be asked again with it."""
    if not conversation_id or not _LEANS.search(question):
        return []
    rows = [m for m in siris.conversation.get_messages(conversation_id) if m.get("role") in ("user", "assistant") and str(m.get("content") or "").strip()]
    at = max((i for i, m in enumerate(rows) if m["role"] == "user" and " ".join(str(m["content"]).split())[:500] == question), default=0)
    return [[m["role"], str(m["content"])[:1500]] for m in rows[max(0, at - 2):at]]


def cancel(siris: "SirisAI", meant: Any) -> list[dict[str, Any]]:
    gone = [e for e in waiting(siris) if meant(e)]
    if gone:
        _put(siris, {e["id"]: None for e in gone})
    return gone


def _put(siris: "SirisAI", changed: dict[int, dict[str, Any] | None]) -> None:
    from app.cortex import later

    with later._lock:  # noqa: SLF001
        rows = [changed.get(e["id"], e) for e in waiting(siris)]
        siris.state.set(KEY, [r for r in rows if r is not None])


async def _well(siris: "SirisAI") -> bool:
    if siris.llm is None:
        return False
    try:
        got = await asyncio.wait_for(siris.llm.generate([{"role": "user", "content": "Reply with the word ready."}]), PROBE_SECONDS)
    except Exception:  # noqa: BLE001 - still away
        return False
    return bool((got.text or "").strip())


def _keeps_home(siris: "SirisAI", conversation_id: str, text: str) -> bool:
    """Whether the answer came from something that stays in the house: your health, money, notes and the like."""
    from app.core import guest
    from app.core.siris import _categorize_tool
    from app.cortex.orchestrator import PRIVATE_TOOLS
    from app.llm.cloud import _PRIVATE

    if _PRIVATE.search(text):
        return True
    used = {m.get("tool_name") for m in siris.conversation.get_messages(conversation_id) if m.get("tool_name")}
    return any(name in PRIVATE_TOOLS or guest.is_personal_tool(name, _categorize_tool(tool) if (tool := siris.tools.get(name)) else "misc") for name in used)


async def _answer(siris: "SirisAI", e: dict[str, Any]) -> str | None:
    """Only reading is allowed: nobody is there to see what it does. In a task of its own, so who's asking stays in it."""
    from app.core.user_context import DEFAULT_USER_ID, set_current_user_id, set_turn_role
    from app.cortex.orchestrator import Cortex

    async def ask() -> str | None:
        set_current_user_id(e.get("user") or DEFAULT_USER_ID)
        set_turn_role("self_test")
        if not e["tries"]:
            for role, said in e.get("after") or []:
                siris.conversation.add_message(f"asked-again-{e['id']}", role=role, content=said)
        result = await Cortex().process(siris, f"asked-again-{e['id']}", e["what"], use_planner=siris.settings.default_use_planner)
        return None if result.error or result.model_down or result.pending_confirmation else (result.response or "").strip() or None

    return await asyncio.wait_for(asyncio.create_task(ask()), ANSWER_SECONDS)


def check(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    from app.core.scheduler import run_on_main_loop
    from app.cortex.whenever import _say

    now = now or datetime.now(UTC)
    items = waiting(siris)
    for e in [e for e in items if now - datetime.fromisoformat(e["asked"]) > KEEP]:
        _put(siris, {e["id"]: None})
        items.remove(e)
        _say(siris, f"asked:{e['id']}", "I couldn't answer your question", f"My model was away for more than three hours. You asked: {e['what']}")
    if not items or not run_on_main_loop(_well(siris)):
        return []
    done = []
    for e in items:
        try:
            said = run_on_main_loop(_answer(siris, e))
        except Exception:  # noqa: BLE001
            logger.info("Answering a question from earlier failed", exc_info=True)
            said = None
        if e["id"] not in {w["id"] for w in waiting(siris)}:   # cancelled while it was being answered
            continue
        if said is None:
            if e["tries"] + 1 < TRIES:
                _put(siris, {e["id"]: {**e, "tries": e["tries"] + 1}})
                break   # it's gone again: the next look asks afresh
            _put(siris, {e["id"]: None})
            _say(siris, f"asked:{e['id']}", "I couldn't answer your question", f"My model is back, but I couldn't work it out. You asked: {e['what']}")
            continue
        _put(siris, {e["id"]: None})
        if e.get("in"):
            try:
                siris.conversation.add_message(e["in"], role="assistant", content=f"You asked: {e['what']}\n\n{said}")
            except Exception:  # noqa: BLE001 - the conversation may be gone
                logger.info("Couldn't add a late answer to its conversation", exc_info=True)
        # What came before it may have been private too, and the answer may repeat it.
        if e.get("after") or _keeps_home(siris, f"asked-again-{e['id']}", f"{e['what']} {said}"):   # a push goes through someone else's server
            siris.attention.raise_item(f"asked:{e['id']}", "alert", f"You asked: {e['what']}"[:200], source="later", severity="info", body=said[:1500])
            if siris.tools.get("notify") is not None:
                try:
                    siris.run_tool("notify", {"title": "SirisAI", "message": "I've answered your question from earlier. Open SirisAI to read it."}, trigger="later: you asked to be told")
                except Exception:  # noqa: BLE001 - it's in the feed either way
                    logger.info("Couldn't push that a question was answered", exc_info=True)
        else:
            _say(siris, f"asked:{e['id']}", f"You asked: {e['what']}"[:200], said[:1500], severity="info")
        done.append({"id": e["id"], "question": e["what"], "answer": said})
    return done


__all__ = ["add", "can", "cancel", "check", "waiting"]
