"""One good question a day, and search measured on what Brad really asks (4.68).

Until now the brain's questions came three at a time on Sunday evening, in with four other lists, and the list itself
was poor. Now one is asked each evening: something Brad asked that Siris had nothing on, else the gap the vault's
engine (3.41) thinks is most worth filling. The question is a push and a card, and while it's open the chat knows what
was asked, so "Hostplus, high growth" is enough of an answer. Fridays (the debrief) and the weekly evening have questions of
their own, so there's none then.

A thumbs-down on an answer from the notes becomes a card too: which note has the answer? Tapping one teaches the
engine (`brain.py question`): that note comes first next time, and the nightly recall check asks the question as well.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.hub.attention import action, register_action

if TYPE_CHECKING:
    from app.core.siris import SirisAI

QUESTION = "brain_question"      # attention source: today's question
WHICH_NOTE = "brain_which_note"  # attention source: a poor answer, and the notes that might hold the right one
OPEN_KEY = "second_brain_open_question"          # {date, question}: what the chat knows was asked
NEVER_KEY = "second_brain_questions_never"       # gaps Brad said not to ask about
LOOKED_KEY = "second_brain_feedback_looked_at"   # the newest thumbs-down already turned into a card
STALE_KEY = "second_brain_stale_asked"           # the day a fact that may be out of date was last asked about
MAX_CARDS = 3
_NOTE_TOOLS = {"brain_search", "brain_get_note", "recall", "recall_entity_facts", "obsidian_search_notes"}


def _key(gap: dict[str, Any]) -> str:
    return f"{gap['title']}|{gap['kind']}|{gap['detail']}"


def _id(text: str) -> str:
    return hashlib.sha1(text.lower().encode()).hexdigest()[:12]


def ask_today(siris: "SirisAI", day: date) -> dict[str, Any]:
    """Send the day's question: what Siris had no answer to first, then the best gap not asked in four weeks."""
    from app.second_brain import jobs

    s = siris.settings
    siris.attention.supersede(QUESTION, "", "A new day")   # yesterday's card makes way, answered or not
    if s.brain_gap_questions <= 0:
        return {"skipped": "turned off"}
    if day.weekday() == s.brain_debrief_day and s.brain_debrief_hour_local is not None:
        return {"skipped": "the Friday debrief asks today"}
    if day.weekday() == s.brain_weekly_day and s.brain_weekly_hour_local is not None:
        return {"skipped": "the weekly questions ask today"}
    asked, never = dict(siris.state.get(jobs.ASKED_KEY) or {}), set(siris.state.get(NEVER_KEY) or [])
    unknown = list(siris.state.get(jobs.UNKNOWN_KEY) or [])
    if unknown:
        siris.state.set(jobs.UNKNOWN_KEY, unknown[1:])
        gap = {"title": unknown[0]["question"], "kind": "unknown", "detail": unknown[0]["date"]}
    else:
        gap = _out_of_date(siris, day, asked, never) or next((g for g in siris.second_brain.gaps()   # best first (engine 3.41)
                    if g["kind"] in ("fill_in", "confirm", "unwritten") and g.get("worth", 1) > 0
                    and _key(g) not in never and jobs._due_again(asked, _key(g), day)), None)
    if gap is None:
        return {"asked": None}
    question = jobs._gap_question(gap)
    asked[_key(gap)] = day.isoformat()
    siris.state.set(jobs.ASKED_KEY, asked)
    siris.state.set(OPEN_KEY, {"date": day.isoformat(), "question": question})
    jobs._push(siris, question + "\n\nReply in chat and I'll keep it.", "Siris: one question")
    siris.attention.raise_item(f"{QUESTION}:{_id(_key(gap))}", "suggestion", question[:300], source=QUESTION, severity="info",
                               body="Reply here or in chat and I'll put it in Siris.", payload={"gap": _key(gap), "title": gap["title"], "kind": gap["kind"], "detail": gap["detail"]},
                               actions=[*([action("still_true", "Still right")] if gap["kind"] == "stale" else []),
                                        action("not_now", "Not now"), action("never", "Don't ask again")])
    return {"asked": gap["title"]}


def _out_of_date(siris: "SirisAI", day: date, asked: dict[str, str], never: set[str]) -> dict[str, str] | None:
    """Once a week the question is a fact that has probably changed (NEXT_VERSION; vault engine 3.85): the car's kilometres, a
    price, something "currently" true months ago."""
    from app.second_brain import jobs
    from app.second_brain.client import SecondBrainError

    last = siris.state.get(STALE_KEY)
    if last and date.fromisoformat(last) + timedelta(days=7) > day:
        return None
    try:
        found = siris.second_brain.stale(20)
    except SecondBrainError:   # an older engine
        return None
    gap = next((g for x in found if (g := {"title": x["title"], "kind": "stale", "detail": x["detail"]})
                and _key(g) not in never and jobs._due_again(asked, _key(g), day)), None)
    if gap is not None:
        siris.state.set(STALE_KEY, day.isoformat())
    return gap


def open_question(siris: "SirisAI", day: date) -> str | None:
    """The question put to Brad today or yesterday, for the chat to understand a bare answer by."""
    found = siris.state.get(OPEN_KEY) or {}
    return found.get("question") if found.get("date", "") >= (day - timedelta(days=1)).isoformat() else None


def gap_of(payload: dict[str, Any]) -> dict[str, str] | None:
    """The gap a question's card is about. One raised before 4.70 kept only its key."""
    if payload.get("title"):
        return {k: str(payload.get(k) or "") for k in ("title", "kind", "detail")}
    parts = str(payload.get("gap") or "").split("|", 2)
    return dict(zip(("title", "kind", "detail"), parts, strict=True)) if len(parts) == 3 else None


def answered(siris: "SirisAI", item: dict[str, Any]) -> None:
    """Brad answered on the card (4.70): it goes, and the question isn't asked again."""
    from app.hub import cards

    payload = siris.attention._payload(item["id"])  # noqa: SLF001
    if payload.get("gap"):
        siris.state.set(NEVER_KEY, [*(siris.state.get(NEVER_KEY) or []), payload["gap"]][-200:])
    siris.state.set(OPEN_KEY, {})
    cards.answered(siris, item, "answered")
    siris.attention.close(item["id"], "done", "Answered")


def _not_now(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    siris.state.set(OPEN_KEY, {})
    return None, "Not now"


def still_true(siris: "SirisAI", payload: dict[str, Any]) -> None:
    siris.second_brain.still_true(payload["title"], payload["detail"])
    siris.state.set(OPEN_KEY, {})


def _still_true(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    still_true(siris, payload)
    return None, "Still right"


def _never(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    siris.state.set(OPEN_KEY, {})
    siris.state.set(NEVER_KEY, [*(siris.state.get(NEVER_KEY) or []), payload.get("gap", "")][-200:])
    return None, "Won't ask again"


# ---- answers that missed ----


def about_the_notes(entry: dict[str, Any]) -> bool:
    """A thumbs-down on a question the notes should have answered: not a request, and not live data."""
    from app.context.engine import _NOT_KNOWLEDGE
    from app.cortex.guards import is_question

    said = str(entry.get("request") or "").strip()
    return 3 <= len(said.split()) <= 40 and is_question(said) and not _NOT_KNOWLEDGE.search(said) \
        and set(entry.get("tools") or []) <= _NOTE_TOOLS


async def ask_which_note(siris: "SirisAI") -> dict[str, Any]:
    """A card for each answer Brad marked wrong since last time, offering the notes that might hold the right one."""
    from app.learning.thumbs import FEEDBACK_KEY

    entries = list(siris.state.get(FEEDBACK_KEY) or [])
    since = str(siris.state.get(LOOKED_KEY) or "")
    fresh = [e for e in entries if str(e.get("at") or "") > since]
    raised = []
    for e in fresh:
        siris.state.set(LOOKED_KEY, str(e.get("at") or ""))
        if not about_the_notes(e):
            continue
        question = " ".join(str(e["request"]).split())[:300]
        found = await asyncio.to_thread(siris.second_brain.search, question, 4)
        titles = [h["title"] for h in found if not str(h.get("path") or "").startswith("04-Archive/")][:4]
        if titles and siris.attention.raise_item(
                f"{WHICH_NOTE}:{_id(question)}", "suggestion", f"Which note answers “{question[:200]}”?", source=WHICH_NOTE,
                severity="info", body="You marked the answer wrong. Pick the note that has the right one, and it comes first next time.",
                actions=[*(action(f"note{i}", t[:60]) for i, t in enumerate(titles)), action("none", "None of these")],
                payload={"question": question, "notes": titles}, reopen=False):
            raised.append(question)
        if len(raised) >= MAX_CARDS:
            break
    return {"raised": raised}


def _pick(number: int) -> Any:
    def pick(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
        note = payload["notes"][number]
        return siris.second_brain.question_learned(payload["question"], note), f"{note} comes first next time"
    return pick


def _none(siris: "SirisAI", item: dict[str, Any], payload: dict[str, Any], trigger: str) -> tuple[Any, str]:
    """Siris doesn't have it, so it's a question to ask him."""
    from app.context.engine import UNKNOWN_KEY
    from app.core import clock

    day = clock.now_local(siris.settings.timezone).date().isoformat()
    kept = [u for u in siris.state.get(UNKNOWN_KEY) or [] if u["question"].lower() != payload["question"].lower()]
    siris.state.set(UNKNOWN_KEY, [*kept, {"date": day, "question": payload["question"]}][-30:])
    return None, "I'll ask you for the answer"


register_action(QUESTION, "still_true", _still_true)
register_action(QUESTION, "not_now", _not_now)
register_action(QUESTION, "never", _never)
for _n in range(4):
    register_action(WHICH_NOTE, f"note{_n}", _pick(_n))
register_action(WHICH_NOTE, "none", _none)
