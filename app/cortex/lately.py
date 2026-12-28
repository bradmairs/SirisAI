"""What went wrong, and what it did for you, without the model (4.109.0).

"Did anything break last night?", "any errors today?", "what was the last error?", "what have you done for me this week?",
from SirisAI's own record. An error is said in plain words, once for each thing that failed. And how often trouble comes
back (NEXT_VERSION): "what keeps going wrong?", "has the freezer been warm before?", "when did the server last go down?".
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
        from app.hub import troubles

        # NEXT_VERSION: what has cleared up since counts too. "Nothing went wrong" was said of a week with the server down twice.
        over = [f"{g['name']}{f' ({troubles.times(g['times'])})' if g['times'] > 1 else ''}" for g in troubles.grouped([t for t in troubles.every(siris, start, end) if not t["open"]])]
        text = ""
        if rows:
            from app.upkeep import plain

            lines = plain.summarise([(r["tool"], r["error"]) for r in rows], 4)
            text = f"{' '.join(line.replace(', because something went wrong', '').replace(' because something went wrong', '') for line in lines)} The last was {_when(siris, rows[-1]['at'])}."
        if cards:
            text += f"{' ' if text else ''}{'Also in' if text else 'In'} your inbox: {_some(list(dict.fromkeys(cards)), 4)}."
        if over:
            text += f"{' ' if text else ''}{'Over now' if text else 'It has cleared up now'}: {_some(over, 4)}."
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


# ---- how often (NEXT_VERSION, app/hub/troubles.py) ----

_AGO = r"(?: (?:lately|recently|this week|this month|in the last month|these days))?"
_KEEPS = _rx(rf"what(?:'s| is)? (?:keeps? (?:on )?(?:going wrong|breaking|failing|happening|playing up)|always (?:going wrong|breaking|failing)){_AGO}|(?:does|is there|has) anything (?:that )?(?:keeps? (?:on )?(?:going wrong|breaking|failing)|kept (?:going wrong|breaking|failing)){_AGO}|what (?:problems|trouble|issues) (?:have (?:there been|we had|i had|you seen|you had)|do we keep having|keep (?:coming back|happening)){_AGO}|what (?:should|do) i (?:need to )?fix (?:first|properly)")
_BEFORE = _rx(r"has (?:that|this|it) (?:ever )?happened before|(?:is this|is that|was that) the first time|how (?:many times|often) (?:has|does) (?:that|this|it) (?:happened?|go wrong)(?: (?:lately|before|recently|this month))?")
_OFTEN = _rx(r"(?P<how>how often|how many times) (?:does|do|did|has|have|is|was|were|are|been) (?:the |my |our |a |an )?(?P<t>.{3,60}?)(?: (?:lately|recently|this month|in the last month|before))?"
             r"|(?:has|have) (?:the |my |our |there been (?:a |any )?)?(?P<t2>.{3,60}?) (?:before|lately|recently)"
             r"|when (?:did|was|were) (?:the |my |our )?(?:last )?(?P<t3>.{3,60}?)")
# What's asked about, and which cards that is. The word has to be there with what went wrong: "when did the server last
# restart" is another question.
_KINDS = (
    ("house:leak:", re.compile(r"\b(?:leak(?:s|ed|ing)?|flood(?:s|ed)?)\b", re.I), "a leak"),
    ("house:warm:", re.compile(r"\b(?:fridge|freezer)\b.*\b(?:warm|hot|defrost\w*|fail(?:ed)?|thaw\w*)\b", re.I), "the fridge or freezer too warm"),
    ("house:open:", re.compile(r"\b(?:door|garage|gate)\b.*\bleft open\b", re.I), "a door left open"),
    ("servers:down:", re.compile(r"\b(?:go(?:es|ne)?|went|been|was|is)?\b ?(?:down|offline|stop(?:ped|s)? answering|unreachable|crash(?:ed|es)?)\b", re.I), "a server down"),
    ("server-backups:", re.compile(r"\bback ?ups?\b.*\b(?:late|fail(?:ed|s)?|miss(?:ed|ing)?|old)\b", re.I), "a late backup"),
)
_PLAIN = frozenset("the a an my our last server servers leak leaks leaked leaking water flood flooded door garage gate left open fridge freezer warm hot too been got get go goes gone went down offline is was be backup backups late fail failed fails old missed "
                   "stop stopped answering crash crashed unreachable be happen happened there any ever".split())


def _count_from(siris: "SirisAI") -> str:
    from app.hub import troubles

    start = troubles.since(siris)
    return f" I've been counting since {start.astimezone(_now(siris).tzinfo):%-d %B}." if _now(siris) - start < timedelta(days=60) else ""


def _keeps(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.hub import troubles

    if not _asks(siris, "sirisai_health"):
        return None
    now = _now(siris)
    groups = troubles.grouped(troubles.every(siris, now - timedelta(days=troubles.DAYS), now))

    def say(found: Any = None) -> str:
        often = [g for g in groups if g["times"] >= troubles.OFTEN]
        if often:
            return f"In the last 30 days: {_some([f'{g['name']} {troubles.times(g['times'])}' for g in often], 5)}. The last was {_when(siris, max(g['last'] for g in often))}.{_count_from(siris)}"
        if groups:
            return f"Nothing keeps going wrong. In the last 30 days: {_some([g['name'] + (' twice' if g['times'] == 2 else '') for g in groups], 5)}.{_count_from(siris)}"
        return f"Nothing has gone wrong in the last 30 days that I know of.{_count_from(siris)}"

    return Instant([("sirisai_health", {})], say, optional=True)


def _history(siris: "SirisAI", rows: list[dict[str, Any]]) -> str:
    """The same thing, newest first."""
    from app.hub import troubles

    last = rows[0]
    if len(rows) == 1:
        return f"Once that I know of: {last['name']}, {_when(siris, last['at'])}{_lasted(last)}.{_count_from(siris)}"
    month = [r for r in rows if _now(siris) - r["at"] <= timedelta(days=troubles.DAYS)]
    much = f"{troubles.times(len(month))} in the last 30 days" if len(month) == len(rows) else f"{troubles.times(len(rows))}, {len(month) if len(month) > 1 else 'one'} of them in the last 30 days" if month else f"{troubles.times(len(rows))}, but not in the last 30 days"
    return f"{last['name'][0].upper()}{last['name'][1:]} {much}. The last was {_when(siris, last['at'])}{_lasted(last)}.{_count_from(siris)}"


def _lasted(row: dict[str, Any]) -> str:
    if row["open"]:
        return ", and it still is"
    if row["over"] is None:
        return ""
    minutes = max(1, round((row["over"] - row["at"]).total_seconds() / 60))
    return f", for about {_count(minutes, 'minute') if minutes < 90 else _count(round(minutes / 60), 'hour') if minutes < 2880 else _count(round(minutes / 1440), 'day')}"


def _before(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Has that happened before?": the trouble there is now, or the last there was in the past two days."""
    from app.hub import troubles

    rows = troubles.every(siris) if _asks(siris, "sirisai_health") else []
    if not rows or not (rows[0]["open"] or _now(siris) - rows[0]["at"] <= timedelta(days=2)):
        return None
    mine = [r for r in rows if r["key"] == rows[0]["key"]]
    if len(mine) == 1:
        return Instant([("sirisai_health", {})], lambda found=None: f"If you mean {mine[0]['name'][0].lower() + mine[0]['name'][1:] if mine[0]['key'].startswith('house:leak') else mine[0]['name']}, it's the first time that I know of.{_count_from(siris)}", optional=True)
    return Instant([("sirisai_health", {})], lambda found=None: _history(siris, mine), optional=True)


def _often(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify
    from app.hub import troubles

    said = m.string
    kind = next(((prefix, name) for prefix, shape, name in _KINDS if shape.search(said)), None)
    if kind is None or not _asks(siris, "sirisai_health"):
        return None
    able = {"servers:down:": getattr(siris, "ssh_client", None), "server-backups:": getattr(siris, "ssh_client", None)}.get(kind[0], getattr(siris, "_home_assistant_client", None))
    if able is None:
        return None
    subject = {clarify._stem(w) for w in clarify._words(m.group("t") or m.group("t2") or m.group("t3") or "") if w not in _PLAIN}  # noqa: SLF001
    every = [r for r in troubles.every(siris) if r["key"].startswith(kind[0])]
    which = {w for w in ("fridge", "freezer") if w in said.lower()}
    if kind[0] == "house:warm:" and len(which) == 1:
        every = [r for r in every if which & set(r["name"].lower().split())]
        kind = (kind[0], f"the {next(iter(which))} too warm")
    rows = [r for r in every if not subject or subject <= {clarify._stem(w) for w in clarify._words(r["name"])}]  # noqa: SLF001
    if not rows:
        if subject:
            return None   # a name it has no card about: something else may be meant ("when did the internet go down")
        return Instant([("sirisai_health", {})], lambda found=None: f"I haven't seen {kind[1]}.{_count_from(siris)}", optional=True)
    if len({r["key"] for r in rows}) > 1:
        groups = troubles.grouped(rows)
        return Instant([("sirisai_health", {})], lambda found=None: f"{_some([f'{g['name']} {troubles.times(g['times'])}' for g in groups], 5)}. The last was {rows[0]['name']}, {_when(siris, rows[0]['at'])}{_lasted(rows[0])}.{_count_from(siris)}", optional=True)
    return Instant([("sirisai_health", {})], lambda found=None: _history(siris, rows), optional=True)


SHAPES = [("last error", _LAST, _last), ("broke", _BROKE, _broke), ("done for me", _DONE, _done), ("what keeps going wrong", _KEEPS, _keeps), ("has it happened before", _BEFORE, _before), ("how often it goes wrong", _OFTEN, _often)]

__all__ = ["SHAPES", "failures"]
