"""What SirisAI couldn't do, or got wrong (4.102.0).

"I haven't done that: I couldn't work out how" was said and forgotten, so the same words failed the same way next week.
Each one is kept here (what you said, what went wrong, how often), for the checks page, "what couldn't you do this
week?" and the weekly report.

Two ways to put one right, and both use your own phrases (app/cortex/taught.py):

- say it another way that works, and SirisAI asks whether the first way should mean that from now on;
- write what it should have done next to it on the checks page.

Kept on this machine only, for five weeks, and never for guests, children or the nightly tests.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.orchestrator import CortexResult

KEY = "stumbles"
LAST = "stumbles:last"   # {conversation id: what just failed there}
KEEP = timedelta(days=35)
MOST = 150
STILL = timedelta(minutes=3)
WHY = {"couldnt": "Couldn't do it", "wrong": "You said it was wrong", "broke": "Something failed"}
_SMALL = frozenset("the a an my our your me i it is are to in on of for and or please can could you would do does did what what's how when where who siris that this with at be".split())


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w' ]+", " ", (text or "").replace("\u2019", "'").lower()).split())


def _fresh(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    return [r for r in rows if datetime.fromisoformat(r["at"]) >= now - KEEP]


def _yours() -> bool:
    from app.core.user_context import get_turn_role

    return get_turn_role() == "adult"


def every(siris: "SirisAI", now: datetime | None = None, days: int | None = None) -> list[dict[str, Any]]:
    """Newest first."""
    now = now or datetime.now(UTC)
    since = now - (timedelta(days=days) if days else KEEP)
    return sorted((r for r in siris.state.get(KEY) or [] if datetime.fromisoformat(r["at"]) >= since), key=lambda r: r["at"], reverse=True)


def note(siris: "SirisAI", said: str, why: str, now: datetime | None = None) -> None:
    from app.core import guest, secrets_guard
    from app.cortex import second_go

    said = secrets_guard.redact(" ".join((said or "").split()))[:200]
    if not _yours() or guest.is_on(siris) or len(_plain(said)) < 4 or second_go.asked(said) is not None:
        return
    now = now or datetime.now(UTC)
    rows = _fresh(list(siris.state.get(KEY) or []), now)
    had = next((r for r in rows if _plain(r["said"]) == _plain(said)), None)
    rows = [r for r in rows if r is not had]
    rows.append({"said": said, "why": why, "at": now.isoformat(), "times": (had["times"] if had else 0) + 1})
    siris.state.set(KEY, rows[-MOST:])


def drop(siris: "SirisAI", said: str) -> bool:
    rows = list(siris.state.get(KEY) or [])
    kept = [r for r in rows if _plain(r["said"]) != _plain(said)]
    siris.state.set(KEY, kept)
    return len(kept) < len(rows)


def failed(prompt: str, result: "CortexResult") -> str | None:
    """Which kind of failure this answer was, or None when it's an answer."""
    from app.cortex import talk

    if result.pending_confirmation or result.permission_denied or result.model_down:
        return None
    if result.error:
        return "broke"
    if result.response and talk.about_something(prompt) and (talk.NOT_DONE in result.response or talk.gave_up(result.response)):
        return "couldnt"
    return None


# NEXT_VERSION: "turn on the heater" and "turn on the TV" aren't one thing said two ways, and nor are two days or two towns.
_DOING = frozenset("turn switch set put make show tell give get play open close start stop on off up down much many there have has been was were not".split())
_WHEN = re.compile(r"\b(?:today|tonight|tomorrow|yesterday|week|weekend|month|year|morning|afternoon|evening|night|mon|tues|wednes|thurs|fri|satur|sun)(?:day)?\b|\d+", re.I)


def _names(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"(?<=[a-z,] )[A-Z][a-z]{2,}", text or "")}


def _related(first: str, then: str) -> bool:
    if {w.lower() for w in _WHEN.findall(first)} != {w.lower() for w in _WHEN.findall(then)} or _names(first) - set(_plain(then).split()) or _names(then) - set(_plain(first).split()):
        return False
    a, b = set(_plain(first).split()) - _SMALL - _DOING, set(_plain(then).split()) - _SMALL - _DOING
    return bool(a & b) or any(len(x) > 4 and len(y) > 4 and x[:5] == y[:5] for x in a for y in b)


_OPENER = re.compile(r"^\W*(?:(?:no|sorry|ok(?:ay)?|well|right|then|um+)\W+)*(?:i (?:mean|meant)|what i meant (?:is|was)|try)\b[:, ]*", re.I)


def after(siris: "SirisAI", conversation_id: str, said: str, result: "CortexResult", easy: bool, now: datetime | None = None) -> str | None:
    """Keeps what failed; after one that did, gives the question to ask once the same thing said another way worked.
    `easy`: it was understood without the model, so what it means is certain."""
    from app.cortex import offer, taught
    from app.cortex.quick import QuickPlan

    now = now or datetime.now(UTC)
    if not _yours():
        return None
    last = {c: r for c, r in (siris.state.get(LAST) or {}).items() if datetime.fromisoformat(r["at"]) > now - STILL}
    before = last.pop(conversation_id, None)
    if (why := failed(said, result)) is not None:
        note(siris, said, why, now)
        last[conversation_id] = {"said": said, "at": now.isoformat()}
    if before is not None or why is not None:
        siris.state.set(LAST, dict(list(last.items())[-20:]) or None)
    if before is None or why is not None or not easy or result.error or result.pending_confirmation or not result.response:
        return None
    means = _OPENER.sub("", said).strip(" .!?")
    if result.response.rstrip().endswith("?") or not (_related(before["said"], means) or _OPENER.match(said)):
        return None
    if siris.tools.get("teach_phrase") is None or taught.wrong(before["said"], means):
        return None
    offer.make(siris, conversation_id, [QuickPlan("teach_phrase", {"phrase": before["said"].strip(" .!?"), "means": means}, None)], now)
    return f"Next time you say \"{before['said'].strip(' .!?')}\", shall I do that?"


def teach(siris: "SirisAI", said: str, means: str) -> dict[str, Any]:
    """From the checks page: `said` means `means` from now on, and leaves the list."""
    from app.cortex import instant, quick, taught

    done = taught.teach(siris, said, means)
    drop(siris, said)
    try:
        known = quick.plan(siris, means) is not None or instant.match(siris, means) is not None
    except Exception:  # noqa: BLE001 - Home Assistant is down, say
        known = True
    return {**done, "known": known, "message": done["message"] + ("" if known else " I'd still have to work that out with the model, so try it once.")}


def told(rows: list[dict[str, Any]], when: str) -> str:
    if not rows:
        return f"Nothing that I know of {when}."
    n = sum(r["times"] for r in rows)
    said = [f"\"{r['said'].strip(' .!?')}\"" + (f" ({r['times']} times)" if r["times"] > 1 else "") for r in sorted(rows, key=lambda r: -r["times"])[:4]]
    more = len(rows) - len(said)
    listed = ", ".join([*said, f"and {more} more"]) if more > 0 else said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"
    return (f"{'One thing' if n == 1 else f'{n} things'} {when} that I couldn't do or got wrong: {listed}. Tell me what one should mean by saying "
            f"\"when I say\", then the words, then what to do.")


def lines(siris: "SirisAI", now: datetime | None = None, days: int = 7) -> list[str]:
    """For the weekly report."""
    rows = every(siris, now, days)
    if not rows:
        return []
    top = "; ".join(r["said"] + (f" ({r['times']}x)" if r["times"] > 1 else "") for r in sorted(rows, key=lambda r: -r["times"])[:5])
    return [f"Couldn't do, or you said it was wrong: {top}{f'; and {len(rows) - 5} more' if len(rows) > 5 else ''}. Teach any of them on the checks page."]


__all__ = ["after", "drop", "every", "failed", "lines", "note", "teach", "told"]
