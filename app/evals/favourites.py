"""Your top 20: the things you ask or say most, tested every night (4.67).

The list starts with twenty everyday ones and is yours to change on the checks page (/checks). Each is answered one of
three ways, and the page says which:

- **instantly**: read straight from the service and worded without the model (app/cortex/instant.py);
- **a command**: done without the model (app/cortex/quick.py);
- **the model**: it picks the tool and writes the answer, as with anything else.

Every night (after the self-test) each one is put through the whole of SirisAI, reading only. It passes when there was
an answer, nothing failed, it didn't give up, and the right tool was used where that's known. A command is only checked
as far as finding the device and what it would do: nothing is switched on at 4 am. Wrong two nights running is one card
for all of them, which closes itself.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete

from app.core import clock
from app.db.models import Message

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

KEY = "favourites:list"
RESULTS_KEY = "favourites:results"
CARD = "favourites:wrong"
MOST = 30
LONGEST = 200
CARD_AFTER = 2
DEFAULTS = (
    "Brief me",
    "What's on today?",
    "What's on tomorrow?",
    "Will it rain today?",
    "What's the weather tomorrow?",
    "Which lights are on?",
    "Turn off all the lights",
    "Is the house locked up?",
    "Who's home?",
    "What's playing?",
    "What did Dom watch last?",
    "What's downloading?",
    "Any new episodes this week?",
    "Do I have any unread emails?",
    "What reminders do I have?",
    "What bills are due soon?",
    "Are any parcels on the way?",
    "How did I sleep last night?",
    "What's my readiness today?",
    "Is the server healthy?",
)
_lock = threading.Lock()


def items(siris: "SirisAI") -> list[str]:
    kept = siris.state.get(KEY)
    return list(DEFAULTS) if kept is None else [str(k) for k in kept]


def save(siris: "SirisAI", wanted: list[str] | None) -> list[str]:
    """The whole list, in order; None puts the starting twenty back."""
    if wanted is None:
        siris.state.set(KEY, None)
        return items(siris)
    clean: dict[str, str] = {}
    for text in wanted:
        text = " ".join(str(text).split())
        if len(text) > LONGEST:
            raise ValueError(f"That one's too long: {text[:60]}...")
        if text:
            clean.setdefault(text.lower().rstrip("?.! "), text)
    if len(clean) > MOST:
        raise ValueError(f"That's {len(clean)}; the most is {MOST}.")
    siris.state.set(KEY, list(clean.values()))
    return list(clean.values())


def how(siris: "SirisAI", ask: str) -> dict[str, Any]:
    """How this would be answered now: {"how": instant | command | model | not_set_up, "note"}. Nothing runs."""
    from app.cortex import clarify, instant, later, quick

    try:
        planned = quick.plan(siris, ask)
        if isinstance(planned, clarify.Question):
            return {"how": "command", "note": f"Asks first: {planned.text}"}
        if isinstance(planned, later.Several) or (planned is not None and planned.tool == "do_later"):
            return {"how": "command", "note": ""}
        if planned is not None:
            reads = siris.tools.get(planned.tool)
            return {"how": "instant" if planned.reply is None and reads is not None and reads.permission.value == "read" else "command", "note": ""}
        if instant.match(siris, ask) is not None:
            return {"how": "instant", "note": ""}
        missing = instant.needs(siris, ask)
        if missing:
            return {"how": "not_set_up", "note": "What it reads isn't set up."}
    except Exception as exc:  # noqa: BLE001 - Home Assistant down, say
        return {"how": "model", "note": f"Couldn't check: {exc}"[:200]}
    return {"how": "model", "note": ""}


def _expected(siris: "SirisAI") -> dict[str, set[str]]:
    """The right tool, for the ones a test already covers."""
    from app.evals import tool_choice

    try:
        return {c["prompt"].strip().lower().rstrip("?.! "): set(c["expect"]) for c in tool_choice.all_cases(siris) if c.get("expect")}
    except (OSError, ValueError):
        return {}


def _judge(ask: str, answer: str, calls: list[str], expect: set[str]) -> tuple[bool | None, str]:
    """(right, why). None: it would change something, so it wasn't tried."""
    from app.second_brain.lookup import gave_up

    used = [c.split("(", 1)[0] for c in calls]
    if any("nightly self-test only" in c for c in calls) or "nightly self-test only" in answer:
        return None, "It changes something, so it isn't tried at night."
    if answer.startswith("(no answer"):
        return False, answer.strip("()").capitalize()[:200]
    if not answer.strip():
        return False, "It said nothing."
    if gave_up(answer):
        return False, "It gave up instead of answering."
    if expect and not expect & set(used):
        return False, f"It should have used {' or '.join(sorted(e.replace('_', ' ') for e in expect)[:2])}, and used {', '.join(u.replace('_', ' ') for u in used) or 'nothing'}."
    return True, ""


def run(siris: "SirisAI", now: datetime | None = None) -> dict[str, Any]:
    """Ask every one, keep how each went, and raise or close the card."""
    from app.core.scheduler import run_on_main_loop
    from app.upkeep import self_test

    if not _lock.acquire(blocking=False):
        raise ValueError("Your top 20 is already being tested.")
    try:
        now = now or datetime.now(UTC)
        today = now.astimezone(clock.get_zone(siris.settings.timezone)).date().isoformat()
        _tidy(siris, now)
        before = (siris.state.get(RESULTS_KEY) or {}).get("results") or {}
        expected = _expected(siris)
        results: dict[str, dict[str, Any]] = {}
        state: dict[str, Any] = {"at": now.isoformat(), "running": True, "done": 0, "of": len(items(siris)), "results": before}
        siris.state.set(RESULTS_KEY, state)
        for n, ask in enumerate(items(siris)):
            plan = how(siris, ask)
            answer, calls, fell_back = "", [], False
            if plan["how"] == "not_set_up" or (plan["how"] == "model" and siris.settings.llm_provider == "none"):
                right, why = None, plan["note"] or "There's no model set up."
            elif plan["how"] == "command":
                right, why = True, plan["note"]
            else:
                # Each in a conversation of its own, or "What's on tomorrow?" would be read as following the one before.
                answers, used = run_on_main_loop(self_test.ask_with_calls(siris, f"self-test-top20-{today}-{n}", [ask]))
                answer, calls = answers[0], used[0]
                fell_back = plan["how"] == "instant" and self_test.answered_by() not in ("", "instant", "quick")
                right, why = _judge(ask, answer, calls, expected.get(ask.strip().lower().rstrip("?.! "), set()) if plan["how"] == "model" else set())
            was = before.get(ask) or {}
            if fell_back and right:
                why = "The quick way didn't work this time, so the model answered."
            nights = 0 if right is not False else (was.get("nights") or 0) + (was.get("day") != today or not was.get("nights"))
            results[ask] = {"how": plan["how"], "right": right, "why": why, "answer": answer[:300], "nights": nights, "day": today}
            siris.state.set(RESULTS_KEY, {**state, "done": n + 1, "results": {**before, **results}})
        found = {"at": now.isoformat(), "running": False, "results": results}
        siris.state.set(RESULTS_KEY, found)
        _card(siris, results)
        return summary(siris)
    finally:
        _lock.release()


def _tidy(siris: "SirisAI", now: datetime) -> None:
    """The tests' own conversations go after two weeks: twenty a night would soon be most of the history."""
    with siris.conversation._session_factory() as session:  # noqa: SLF001
        session.execute(delete(Message).where(Message.conversation_id.like("self-test%"), Message.created_at < (now - timedelta(days=14)).replace(tzinfo=None)))
        session.commit()


def _card(siris: "SirisAI", results: dict[str, dict[str, Any]]) -> None:
    wrong = [(ask, r) for ask, r in results.items() if r["nights"] >= CARD_AFTER]
    if not wrong:
        siris.attention.resolve_key(CARD, "All of your top 20 are answered again")
        return
    from app.upkeep.alerts import raise_alert

    raise_alert(siris, CARD, f"{len(wrong)} of your top {len(results)} {'isn' if len(wrong) == 1 else 'aren'}'t being answered",
                "\n".join(f"\"{ask}\": {r['why']}" for ask, r in wrong[:8]), severity="attention")


def summary(siris: "SirisAI") -> dict[str, Any]:
    """The list with how each is answered and how it went: for the checks page and the weekly summary."""
    kept = siris.state.get(RESULTS_KEY) or {}
    results = kept.get("results") or {}
    rows = [{"ask": ask, **how(siris, ask), **{k: (results.get(ask) or {}).get(k) for k in ("right", "why", "answer", "nights")}} for ask in items(siris)]
    tried = [r for r in rows if r["right"] is not None]
    return {"items": rows, "at": kept.get("at"), "running": bool(kept.get("running")) and _lock.locked(), "done": kept.get("done"), "of": kept.get("of"),
            "passed": sum(bool(r["right"]) for r in tried), "tried": len(tried), "yours": siris.state.get(KEY) is not None, "most": MOST}


def start(siris: "SirisAI") -> dict[str, Any]:
    if _lock.locked():
        raise ValueError("Your top 20 is already being tested.")

    def go() -> None:
        try:
            run(siris)
        except Exception:  # noqa: BLE001
            logger.exception("Testing the top 20 failed")

    threading.Thread(target=go, name="top-20", daemon=True).start()
    return {"started": True}


__all__ = ["items", "save", "how", "run", "summary", "start", "DEFAULTS"]
