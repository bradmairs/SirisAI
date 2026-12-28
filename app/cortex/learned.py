"""What it has noticed, without the model (NEXT_VERSION): "what have you learned?", "what habits have you noticed?",
"what could you automate for me?", and then "automate the first one" or "forget the second one".

The habits are app/anticipation/habits.py's and the rest app/learning/learners.py's.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _Miss, _rx
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

LISTED_KEY = "habits:listed"   # {at, rows: [{id, what}]}: the ones just read out, for "the first one"
LISTED_FOR = timedelta(minutes=15)
_MOST = 3
_NTH = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2}

_HABITS = _rx(r"(?:what|which|any|do i have any|have i got any)(?: of my)? (?:habits?|patterns?|routines?) (?:have you|did you|do you|you've|you have)(?: (?:noticed|seen|spotted|found|picked up(?: on)?|see))?(?: (?:lately|recently|so far|yet|for me))?"
              r"|have you (?:noticed|seen|spotted|found|picked up(?: on)?) any (?:new )?(?:habits?|patterns?)(?: (?:lately|recently|of mine|so far|yet))?"
              r"|what (?:do|did) (?:i|we) (?:always |usually |normally )?do by hand(?: (?:every day|most days))?"
              r"|what (?:else )?(?:could|can|should) (?:you|i|we) automate(?: (?:for me|here|at home|around the house|in the house))?|what(?:'s| is) worth automating"
              r"|(?:do you have |have you got |got |give me )?(?:any |some )?(?:automation (?:ideas?|suggestions?)|ideas? for automations?|suggestions? for automations?)(?: for me)?")
_LEARNED = _rx(r"what (?:have you|did you|you've|you have) (?:learn(?:ed|t)|noticed|picked up)(?: (?:about (?:me|us|the house|my house|my home|this house)|from me|by yourself|on your own|lately|recently|so far|this week|yet))*"
               r"|what are you learning(?: (?:about me|from me|about the house|at the moment|right now|now))?|have you (?:learn(?:ed|t)|noticed|picked up) anything(?: new)?(?: (?:about me|about us|about the house|lately|recently|this week|yet))*|are you (?:still )?learning(?: anything)?(?: (?:about me|from me))?")
_DO = re.compile(r"^(?:yes,? |ok(?:ay)?,? |please )*(?:automate|set up|create|make|add) (?:(?:the |that )(?P<n>first|second|third|1st|2nd|3rd|last|only)(?: (?:one|habit|suggestion|idea|automation))?|(?P<it>that (?:habit|suggestion|idea)))(?: for me| please)*$", re.I)
_DONT = re.compile(r"^(?:no,? |please )*(?:dismiss|forget|ignore|skip|drop|don't (?:automate|suggest|set up)|do not (?:automate|suggest)|never suggest) (?:(?:the |that )(?P<n>first|second|third|1st|2nd|3rd|last|only)(?: (?:one|habit|suggestion|idea|automation))?|(?P<it>that (?:habit|suggestion|idea)))(?: again| please)*$", re.I)


def _habits(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "habit_suggestions"):
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or "open" not in found:
            raise _Miss
        rows = sorted(found["open"], key=lambda r: -(r.get("days_seen") or 0) / max(r.get("days_possible") or 1, 1))
        siris.state.set(LISTED_KEY, {"at": datetime.now(UTC).isoformat(), "rows": [{"id": r["id"], "what": r["automation"]["alias"]} for r in rows[:_MOST]]})
        if not rows:
            looked = found.get("looked") or {}
            if not looked.get("changes"):
                return "I have nothing to go by: Home Assistant's logbook came back empty."
            if looked.get("days", 0) < 5:
                return "It's too soon to say: Home Assistant only has a few days of what's been switched, and I need about a week."
            return f"Nothing new. I went through {looked['days']} days of what's been switched by hand, and nothing happens at the same time often enough to automate."
        lines = [r["description"].rstrip(".") for r in rows[:_MOST]]
        if len(rows) == 1:
            return f"{lines[0]}. Say \"automate that habit\" and I'll set it up."
        said = " ".join(f"{i}. {line}." for i, line in enumerate(lines, 1))
        more = f" There {'is' if len(rows) == _MOST + 1 else 'are'} {len(rows) - _MOST} more in your inbox." if len(rows) > _MOST else ""
        return f"{said}{more} Say \"automate the first one\", or \"forget the second one\"."

    return Instant([("habit_suggestions", {})], say)


def _learned(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "learning_status"):
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found.get("text"):
            raise _Miss
        return str(found["text"]) + (" Ask \"what habits have you noticed?\" to hear them." if any(r["key"] == "habits" and r.get("waiting") for r in found["learners"]) else "")

    return Instant([("learning_status", {})], say)


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Automate the first one", straight after they were read out. Setting one up still asks for an OK."""
    from app.cortex.quick import QuickPlan

    text = text.strip().rstrip(".!")
    do, dont = _DO.match(text), _DONT.match(text)
    listed = siris.state.get(LISTED_KEY) if do or dont else None
    if not listed or datetime.fromisoformat(listed["at"]) < datetime.now(UTC) - LISTED_FOR:
        return None
    rows, m = listed["rows"], do or dont
    assert m is not None
    n = (m.group("n") or "").lower()
    if (n == "only" or m.group("it")) and len(rows) != 1:
        return None
    at = len(rows) - 1 if n == "last" else _NTH.get(n, 0)
    if not 0 <= at < len(rows):
        return None
    if do:
        return QuickPlan("accept_habit_suggestion", {"suggestion_id": rows[at]["id"], "what": rows[at]["what"]}, "Done, it's set up in Home Assistant.")
    return QuickPlan("dismiss_habit_suggestion", {"suggestion_id": rows[at]["id"]}, "Okay, I won't suggest that again.")


SHAPES = [("habits", _HABITS, _habits), ("learned", _LEARNED, _learned)]

__all__ = ["SHAPES", "command"]
