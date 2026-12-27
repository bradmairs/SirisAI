"""When you last did something (NEXT_VERSION): "I changed the water filter", then "when did I last change it?".

Each time is kept with its day. Asked, SirisAI says when, how long ago, and how often you usually do it once it has been
done three times. Something SirisAI wasn't told is looked for in SirisOS (a shop, a walk, a workout, a dinner). It never
reminds you by itself: ask "what am I due to do?".
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from statistics import median
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

MOST = 1000
OVERDUE = 1.25   # this much longer than usual
_IRREGULAR = {"did": "do", "done": "do", "went": "go", "gone": "go", "gave": "give", "given": "give", "took": "take", "taken": "take", "bought": "buy", "paid": "pay", "swept": "sweep",
              "had": "have", "got": "get", "saw": "see", "seen": "see", "ate": "eat", "drove": "drive", "made": "make", "ran": "run", "wrote": "write", "sent": "send", "shaved": "shave",
              "topped": "top", "mopped": "mop", "swapped": "swap", "stripped": "strip", "trimmed": "trim", "scrubbed": "scrub", "planted": "plant"}
_NO_MATTER = frozenset("the my our a an some of at in on to for with up out and i we last again just his her their".split())


def _key() -> str:
    from app.core.user_context import DEFAULT_USER_ID, get_current_user_id

    who = get_current_user_id() or DEFAULT_USER_ID
    return "done_log" if who == DEFAULT_USER_ID else f"done_log:{who}"


def every(siris: "SirisAI") -> list[dict[str, Any]]:
    return list(siris.state.get(_key()) or [])


def _stem(word: str) -> str:
    word = _IRREGULAR.get(word, word)
    for end in ("ing", "ied", "ed", "es", "s", "e", "y"):
        if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
            return word[: -len(end)]
    return word


def words(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[\w']+", text.lower()) if w not in _NO_MATTER}


def _today(siris: "SirisAI") -> date:
    return clock.now_local(siris.settings.timezone).date()


def ago(on: date, today: date) -> str:
    days = (today - on).days
    if days <= 1:
        return "today" if days == 0 else "yesterday"
    day = f"{on:%A} {on.day} {on:%B}" + (f" {on.year}" if on.year != today.year else "")
    return f"{span(days)} ago, on {day}"


def span(days: float) -> str:
    days = round(days)
    if days < 21:
        return f"{days} day{'' if days == 1 else 's'}"
    if days < 70:
        return f"{round(days / 7)} weeks"
    if days < 700:
        return f"{round(days / 30.4)} months"
    return f"{days / 365.25:.1f}".removesuffix(".0") + " years"


def find(siris: "SirisAI", what: str) -> list[dict[str, Any]]:
    """Every time of it, oldest first. All the words asked for have to be in it."""
    wanted = words(what)
    return sorted((r for r in every(siris) if wanted and wanted <= words(r["what"])), key=lambda r: (r["on"], r["id"]))


def usual(rows: list[dict[str, Any]]) -> float | None:
    """How many days there usually are between times, from three on."""
    days = sorted({date.fromisoformat(r["on"]) for r in rows})
    return float(median((b - a).days for a, b in zip(days, days[1:], strict=False))) if len(days) >= 3 else None


def add(siris: "SirisAI", what: str, on: str = "") -> dict[str, Any]:
    what, today = " ".join(what.split()).strip(" .!?"), _today(siris)
    if not words(what):
        raise ValueError("Tell me what you did.")
    day = date.fromisoformat(on[:10]) if on else today
    if day > today:
        raise ValueError("That hasn't happened yet. I can set a reminder for it.")
    rows = every(siris)
    before = [r for r in find(siris, what) if r["on"] < day.isoformat() and words(r["what"]) == words(what)]
    row = {"id": max((r["id"] for r in rows), default=0) + 1, "what": what, "on": day.isoformat()}
    siris.state.set(_key(), [*rows, row][-MOST:])
    said = f"Noted: you {what} {ago(day, today) if day >= today - timedelta(days=1) else 'on ' + ago(day, today).split(' on ', 1)[-1]}."
    if before:
        said += f" The time before was {span((day - date.fromisoformat(before[-1]['on'])).days)} earlier."
    return {**row, "message": said}


def remove(siris: "SirisAI", row_id: int) -> dict[str, Any]:
    rows = every(siris)
    gone = next((r for r in rows if r["id"] == row_id), None)
    if gone is None:
        raise ValueError("I don't have that one.")
    siris.state.set(_key(), [r for r in rows if r["id"] != row_id])
    return {"removed": gone, "message": f"Okay, I've taken that back: {gone['what']}."}


def last(siris: "SirisAI", what: str) -> dict[str, Any] | None:
    rows, today = find(siris, what), _today(siris)
    if not rows:
        return None
    latest, often = rows[-1], usual(rows)
    text = f"You last {latest['what']} {ago(date.fromisoformat(latest['on']), today)}."
    if often:
        text += f" It's usually about every {span(often)}." if often >= 2 else " It's usually about every day."
    return {"what": latest["what"], "on": latest["on"], "times": len(rows), "usual_days": often, "text": text}


def due(siris: "SirisAI") -> list[dict[str, Any]]:
    """What has gone longer than it usually does, the most overdue first."""
    today, groups = _today(siris), {}   # type: ignore[var-annotated]
    for r in every(siris):
        groups.setdefault(frozenset(words(r["what"])), []).append(r)
    out = []
    for rows in groups.values():
        rows.sort(key=lambda r: r["on"])
        often, since = usual(rows), (today - date.fromisoformat(rows[-1]["on"])).days
        if often and often >= 2 and since > often * OVERDUE:
            out.append({"what": rows[-1]["what"], "on": rows[-1]["on"], "days": since, "usual_days": often, "text": f"you last {rows[-1]['what']} {span(since)} ago, and it's usually every {span(often)}"})
    return sorted(out, key=lambda r: -r["days"] / r["usual_days"])


__all__ = ["add", "ago", "due", "every", "find", "last", "remove", "span", "usual", "words"]
