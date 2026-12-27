"""What this turn's actions really came to (NEXT_VERSION).

run_tool checks an action after it runs. The answer was already worded by then: "Done, the lamp is off", with "Heads up:
I checked afterwards and 'light.lamp' is 'on'" under it. The checks of a turn are kept here, so a command's own answer can
say what happened instead. They're the turn's own: before, one that failed earlier in the conversation was brought up again
after the next thing that worked.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from app.core.followup import devices
from app.plugins.base import ToolVerification

_turn: ContextVar[list[dict[str, Any]] | None] = ContextVar("siris_turn_checks", default=None)


def begin() -> None:
    _turn.set([])


def note(name: str, arguments: dict[str, Any], check: ToolVerification) -> None:
    """Tools run in other threads, which share the turn's list."""
    kept = _turn.get()
    if kept is not None:
        kept.append({"tool": name, "arguments": arguments, "check": check, "said": False})


def failed(names: set[str] | None = None) -> list[dict[str, Any]]:
    """What didn't take and hasn't been said yet. Something still on its way hasn't failed, and only the last thing asked
    of a device counts: "no, 50" puts the lamp back first, and how that went doesn't matter."""
    rows = _turn.get() or []
    out = []
    for i, r in enumerate(rows):
        check, after = r["check"], [x for x in rows[i + 1:] if x["tool"] == r["tool"]]
        if check.verified or check.pending or r["said"] or names is not None and r["tool"] not in names:
            continue
        if any(x["arguments"] == r["arguments"] or check.missed and set(check.missed) <= devices(x["arguments"], None) for x in after):
            continue
        out.append(r)
    return out


def take(name: str) -> ToolVerification | None:
    """The check of the call that has just run, when it failed: it's being said now, so it isn't said twice."""
    rows = _turn.get() or []
    if not rows or rows[-1]["tool"] != name or rows[-1]["said"] or rows[-1]["check"].verified or rows[-1]["check"].pending:
        return None
    rows[-1]["said"] = True
    check: ToolVerification = rows[-1]["check"]
    return check


def instead(reply: str, check: ToolVerification) -> str:
    """The command's own words, put right. "Done, the Lamp and the Strip are off." -> "The Strip isn't responding." """
    detail = check.detail.rstrip(".") + "."
    several = check.missed and reply.count(",") + reply.count(" and ") >= 2 and len(check.missed) == 1 or "lights are" in reply or "all the" in reply
    return f"Done, except {detail[:1].lower() + detail[1:]}" if several and check.missed else detail


def promise(again: bool) -> str:
    return "I'll try once more in a moment, and tell you if it still doesn't work." if again else "I'll look again in a minute or two, and tell you if it still hasn't."


__all__ = ["begin", "failed", "instead", "note", "promise", "take"]
