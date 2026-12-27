"""What went wrong, and what it did for you, without the model (NEXT_VERSION).

"Did anything break last night?", "any errors today?", "what was the last error?", "what have you done for me this week?",
from SirisAI's own record. An error is said in plain words, once for each thing that failed.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _count, _day, _join, _now, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_PERIOD = r"(?P<when{0}>today|yesterday|last night|overnight|this morning|this week|in the last (?:day|week)|while i was (?:asleep|sleeping|in bed)|lately|recently)"
_BROKE = _rx(rf"(?:did|has) anything (?:break|broken|go(?:ne)? wrong|fail(?:ed)?|crash(?:ed)?|stop(?:ped)? working)(?: {_PERIOD.format('')})?|what (?:broke|went wrong|failed|crashed|has(?:n't| not) worked|didn't work)(?: {_PERIOD.format('2')})?"
             rf"|(?:(?:were|are) there |have you had |did you (?:have|get) )?any (?:errors|failures|problems with you)(?: {_PERIOD.format('3')})?")
_LAST = _rx(r"(?:show me |what(?:'s| is| was) |tell me )(?:the |your )?(?:last|latest|most recent) (?:error|failure|thing that (?:failed|went wrong|broke))|what(?:'s| was) the last thing (?:that )?(?:failed|went wrong|broke)")
_DONE = _rx(rf"what (?:have you|did you|'ve you) (?:done|do|been doing|been up to|get done|get up to)(?: for me| on your own| by yourself)* {_PERIOD.format('')}")


def _span(siris: "SirisAI", when: str | None) -> tuple[datetime, datetime, str]:
    now = _now(siris)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    when = (when or "today").lower()
    if when == "yesterday":
        return (midnight - timedelta(hours=2)).replace(hour=0), midnight, "yesterday"
    if when in ("last night", "overnight") or when.startswith("while"):
        return (midnight - timedelta(hours=2)).replace(hour=21), min(now, midnight.replace(hour=8)), "last night"
    if when == "this morning":
        return midnight.replace(hour=5), now, when
    if "week" in when or when in ("lately", "recently"):
        return now - timedelta(days=7), now, "in the last week"
    return (now - timedelta(days=1), now, "in the last day") if "last day" in when else (midnight, now, "today")


def failures(siris: "SirisAI", start: datetime, end: datetime) -> list[dict[str, Any]]:
    """What didn't work, oldest first: not what was refused or waits for an OK, which is meant to happen."""
    from app.audit.digest import _refused

    out = []
    for e in siris.audit.since(start.astimezone(UTC), limit=5000):
        at = datetime.fromisoformat(str(e["created_at"]).replace("Z", "+00:00"))
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        if e.get("error") and at <= end and e["tool_name"] != "approval_pin" and not _refused(e["error"]):
            out.append({"tool": e["tool_name"], "error": str(e["error"]), "at": at})
    return out


def _when(siris: "SirisAI", at: datetime) -> str:
    now = _now(siris)
    local = at.astimezone(now.tzinfo)
    return f"at {_clock(local)}" if local.date() == now.date() else f"{_day(local.date(), now.date())} at {_clock(local)}"


def _named(tool: str) -> str:
    from app.upkeep import plain

    return plain.service(tool)


def _plainly(error: str) -> str:
    from app.upkeep import plain

    return plain.reason(error).replace("something went wrong", "").strip().rstrip(".")


def _broke(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisai_health"):
        return None
    start, end, said = _span(siris, m.group("when") or m.group("when2") or m.group("when3"))

    def say(found: Any = None) -> str:
        rows = failures(siris, start, end)
        cards = []
        for c in siris.attention.list("open", limit=100):
            at = datetime.fromisoformat(str(c["created_at"]).replace("Z", "+00:00"))
            at = at if at.tzinfo else at.replace(tzinfo=UTC)
            if start <= at <= end and c.get("severity") in ("attention", "urgent"):
                cards.append(str(c["title"]).rstrip("."))
        text = ""
        if rows:
            from app.upkeep import plain

            lines = plain.summarise([(r["tool"], r["error"]) for r in rows], 4)
            text = f"{' '.join(line.replace(', because something went wrong', '').replace(' because something went wrong', '') for line in lines)} The last was {_when(siris, rows[-1]['at'])}."
        if cards:
            text += f"{' ' if text else ''}{'Also in' if text else 'In'} your inbox: {_some(list(dict.fromkeys(cards)), 4)}."
        return text or f"No, nothing went wrong {said} that I know of."

    return Instant([("sirisai_health", {})], say, optional=True)


def _last(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisai_health"):
        return None

    def say(found: Any = None) -> str:
        now = _now(siris)
        rows = failures(siris, now - timedelta(days=14), now)
        if not rows:
            return "There hasn't been one in the last two weeks."
        r = rows[-1]
        name, why = _named(r["tool"]), _plainly(r["error"])
        return f"{name[0].upper()}{name[1:]}, {_when(siris, r['at'])}{f': {why}' if why else ''}."

    return Instant([("sirisai_health", {})], say, optional=True)


def _done(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """For you, when you asked; and on its own."""
    if not _asks(siris, "what_did_you_do"):
        return None
    start, end, said = _span(siris, m.group("when"))
    if said == "today" or not (re.search(r"for me|week|asleep|sleeping|in bed", m.group(0), re.I)):
        return None   # the everyday answer has it

    def say(found: Any = None) -> str:
        from app.audit.autonomy import _describe, is_autonomous
        from app.plugins.base import ToolPermission

        own: list[str] = []
        asked: Counter[str] = Counter()
        for e in siris.audit.since(start.astimezone(UTC), limit=5000):
            at = datetime.fromisoformat(str(e["created_at"]).replace("Z", "+00:00"))
            tool = siris.tools.get(e["tool_name"])
            if e.get("error") or e.get("confirmation_required") or (at if at.tzinfo else at.replace(tzinfo=UTC)) > end or tool is None or tool.permission is ToolPermission.READ:
                continue
            if is_autonomous(e.get("trigger")):
                own.append(_describe(e))
            else:
                asked[_named(e["tool_name"])] += 1
        parts = []
        if asked:
            n = sum(asked.values())
            parts.append(f"You asked me for {_count(n, 'thing')} {said}: mostly {_join([f'{name} ({k})' for name, k in asked.most_common(3)])}." if len(asked) > 1 else f"You asked me for {_count(n, 'thing')} {said}, all {next(iter(asked))}.")
        if own:
            what = list(dict.fromkeys(own))
            parts.append(f"On my own I did {_count(len(own), 'thing')}: {_some([w[:1].lower() + w[1:] for w in what], 4)}.")
        return " ".join(parts) or f"Nothing {said}, apart from answering questions."

    return Instant([("what_did_you_do", {"hours": 24})], say, optional=True)


SHAPES = [("last error", _LAST, _last), ("broke", _BROKE, _broke), ("done for me", _DONE, _done)]

__all__ = ["SHAPES", "failures"]
