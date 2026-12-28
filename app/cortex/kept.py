"""What it's been told to remember, looked after without the model (4.109.0).

"Note to self, buy a new tap", "what do you remember about me?", "what was the last thing I told you?", "where did I
park?", "which filter does the fridge take?", "the spare key is in the shed now", "forget where I parked". Forgetting one
says what it was, so it can be put back by saying it again; more than one that fits is asked about.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _count, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

_SECRET = re.compile(r"\b(?:passwords?|passcodes?|pins?|(?:alarm|door|gate|garage|access|security|entry|safe|lock) codes?|combination|api key|token|card number)\b", re.I)
_NOTE = re.compile(r"^(?:(?:a )?(?:note|memo)(?: to (?:self|myself))|(?:write|jot|note|take) (?:this |it )?down|(?:make|take|write|add|leave) (?:me )?a (?:quick )?note|jot)[:,]?(?: that| to say| saying| to)?[:,]? (?P<what>.+)$", re.I)
_LAST = _rx(r"what(?:'s| is| was) the (?:last|latest|most recent) (?:thing|note) (?:i (?:told you|asked you to remember|gave you|said to remember)|you (?:remember(?:ed)?|saved|noted))(?: to remember)?|what did i (?:just|last) (?:tell you|ask you to remember)")
_ALL = _rx(r"what do you (?:remember|know)(?: about me)?|what (?:have|did) i (?:told|tell|asked|ask) you(?: to remember)|(?:list|show me|tell me|read(?: me)?|what(?:'s| is| are)) (?:everything|all|all the things) (?:that )?(?:you (?:remember|know)|i(?:'ve| have)? (?:told|asked) you(?: to remember)?)(?: about me)?"
           r"|(?P<count>how (?:many|much) (?:things |notes |memories )?(?:do you remember|have you (?:remembered|saved)|have i told you))|(?:list|show me|read(?: me)?|what are) my (?:notes|memories)")
_FORGET = re.compile(r"^(?:forget|delete|remove|erase)(?: the (?:note|memory))?(?: (?:about|that says?|that|saying))? (?P<what>.+?)(?: from (?:your|my) (?:memory|memories|notes))?$", re.I)
_LAST_ONE = re.compile(r"^(?:the )?(?:last|latest) (?:thing|note|one|memory)(?: (?:i told you|you remembered|i asked you to remember|you saved))?$", re.I)
_NOT_MEMORIES = re.compile(r"\b(?:it|that|this|them|timers?|reminders?|alarms?|lists?|events?|appointments?|meetings?|emails?|automations?|routines?|scenes?|protocols?|everything|all|phrase|conversation|chat|lights?|downloads?|files?|containers?)\b", re.I)
_CHANGED = re.compile(r"^(?:actually,? |no,? )?(?:i(?:'ve)? moved (?P<moved>(?:the|my|our) [\w' \-]+?) (?P<to>to|into) (?P<place>.+)|(?P<what>(?:the|my|our) [\w' \-]+?) (?P<be>is|are) (?:now |actually )?(?P<where>(?:in|on|under|behind|beside|next to|inside|above|below|near|at|with|by) .+?)(?P<now> now| instead)?)$", re.I)
_WHERE_I = _rx(r"where (?:did|have) (?:i|we) (?P<did>park(?:ed)?(?: the car)?)")
_WHICH = _rx(r"(?:which|what)(?: (?:size|kind|type|sort|brand|colou?r|model) (?:of )?)? ?(?P<thing>[\w\-]+(?: [\w\-]+)?) (?:does|do|did|is|are) (?:the |my |our |i |we )?(?P<of>[\w' \-]+?)(?: (?:take|use|need|have|like|on|in|for))?|what (?P<thing2>[\w\-]+) (?:is|are) (?:in|for|on) (?:the |my )?(?P<of2>[\w' \-]+?)")
_SMALL = frozenset("the my our your a an i we is are was were it to of in on at for and or that this with now does do did what which where kept keep about note".split())
_PLAIN_FACTS = frozenset("time date day weather temperature number room rooms light lights song film movie show version model container containers automation automations meeting meetings task tasks email emails".split())


def _stems(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", re.sub(r"'s\b", "", text.lower())):
        if w not in _SMALL and len(w) > 1:
            out.add(re.sub(r"(?:ing|ed|s)$", "", w) if len(w) > 4 else w.rstrip("s") or w)
    return out


def _every(siris: "SirisAI") -> list[dict[str, Any]]:
    return [r for r in siris.memory.list_all() if str(r.get("content") or "").strip()]   # newest first


def _said(r: dict[str, Any]) -> str:
    text = re.sub(r"\bmy\b", "your", str(r["content"]).strip().rstrip(". "), flags=re.I)
    text = re.sub(r"\bI\b(?!')", "you", text)
    return text[0].upper() + text[1:]


def _fits(rows: list[dict[str, Any]], wanted: set[str]) -> list[dict[str, Any]]:
    return [r for r in rows if wanted and wanted <= _stems(str(r["content"]))]


def _can(siris: "SirisAI", *names: str) -> bool:
    from app.cortex.mine import _asks

    return _asks(siris, *names)


def _last(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    known = _every(siris) if _can(siris, "recall") else []
    return Instant([("recall", {})], lambda _f: f"{_said(known[0])}.") if known else None


def _all(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _can(siris, "recall"):
        return None
    known = _every(siris)
    if not known:
        return None   # there may be something in the longer notes
    if m.group("count"):
        return Instant([("recall", {})], lambda _f: f"{_count(len(known), 'thing')}. The latest: {_said(known[0])}.")
    more = f" That's the latest 8 of {len(known)}: the rest are in SirisAI, under Memory." if len(known) > 8 else ""
    return Instant([("recall", {})], lambda _f: f"{'. '.join(_said(r) for r in known[:8])}.{more}")


def _parked(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _can(siris, "recall"):
        return None
    hits = [r for r in _every(siris) if re.search(r"\bpark(?:ed)?\b|\bcar(?:'s| is) (?:in|on|at)\b", str(r["content"]), re.I)]
    return Instant([("recall", {"query": "parked"})], lambda _f: f"{_said(hits[0])}.") if hits else Instant([], lambda: "You haven't told me. Next time say \"I parked on level 3\" and I'll remember.")


def _which(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Which filter does the fridge take?": only when one thing it was told has every word of it."""
    thing, of = m.group("thing") or m.group("thing2"), m.group("of") or m.group("of2")
    if not _can(siris, "recall") or set(thing.lower().split()) & _PLAIN_FACTS or not _stems(of):
        return None
    hits = _fits(_every(siris), _stems(thing) | _stems(of))
    return Instant([("recall", {"query": f"{thing} {of}"})], lambda _f: f"{_said(hits[0])}.") if len(hits) == 1 else None


def _forget(siris: "SirisAI", what: str) -> "QuickPlan | Question | None":
    from app.cortex.clarify import MOST, Option, Question
    from app.cortex.quick import QuickPlan

    rows = _every(siris)
    if _LAST_ONE.match(what):
        hits = rows[:1]
    elif _NOT_MEMORIES.search(re.sub(r"^that ", "", what)) or len(what) > 100:
        return None
    else:
        hits = _fits(rows, _stems(re.sub(r"^(?:where|what|which|who|when)\b|\b(?:(?:due|expiry|renewal) )?date$", "", what, flags=re.I)))
    if not hits or len(hits) > MOST:
        return None
    notes = " It may still be in your Siris notes." if getattr(siris, "second_brain", None) is not None else ""

    def step(r: dict[str, Any]) -> QuickPlan:
        return QuickPlan("delete_memory", {"memory_id": r["id"]}, f"Forgotten: \"{str(r['content']).strip().rstrip('.')}\".{notes}")

    if len(hits) == 1:
        return step(hits[0])
    return Question([Option(str(r["content"]).strip().rstrip(".")[:80], p.tool, p.arguments, p.reply) for r in hits for p in [step(r)]], text="Which should I forget?")


def command(siris: "SirisAI", text: str) -> "QuickPlan | Several | Question | None":
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

    if (m := _NOTE.match(text)) and siris.tools.get("remember") is not None:
        what = m.group("what").strip().rstrip(".")
        if _SECRET.search(what) or len(what) < 3 or re.fullmatch(r"(?:it|that|this|something)", what, re.I):
            return None
        return QuickPlan("remember", {"content": what[0].upper() + what[1:]}, f"Noted: {what[0].upper() + what[1:]}.")
    if siris.tools.get("delete_memory") is None or siris.tools.get("recall") is None:
        return None
    if m := _FORGET.match(text):
        return _forget(siris, m.group("what")) if re.match(r"forget|.*\b(?:note|memory|memories|notes)\b", text, re.I) else None
    m = _CHANGED.match(text)
    if m is None or siris.tools.get("remember") is None:
        return None
    # "The spare key is in the shed now": only when it was told somewhere else before.
    what = (m.group("what") or m.group("moved")).strip()
    where = m.group("where") or f"{'in' if m.group('to').lower() == 'into' else 'at' if not re.match(r'(?:the|my|our) ', m.group('place'), re.I) else 'in'} {m.group('place')}"
    be = m.group("be") or ("are" if what.endswith("s") and not what.endswith("ss") else "is")
    before = [r for r in _every(siris) if (old := re.match(r"^(?P<w>.+?) (?:is|are|lives?)(?: parked| kept| stored| hidden)? (?:in|on|under|behind|beside|next to|inside|above|below|near|at|with|by) ", str(r["content"]), re.I)) and _stems(old.group("w")) == _stems(what)]
    if len(before) != 1:
        return None
    new = f"{what[0].upper()}{what[1:]} {be} {where}"
    yours = re.sub(r"\bmy\b", "your", new[0].lower() + new[1:], flags=re.I)
    # The old one goes first: remembering beside it can be taken for the same thing said again, and keep the old place.
    return Several([QuickPlan("delete_memory", {"memory_id": before[0]["id"]}, "Changed."), QuickPlan("remember", {"content": new}, "Noted.")], reply=f"Okay, {yours} now. It was: {_said(before[0])[0].lower() + _said(before[0])[1:]}.")


SHAPES = [("last told", _LAST, _last), ("all told", _ALL, _all), ("parked", _WHERE_I, _parked)]
WHICH = [("told which", _WHICH, _which)]   # after everything else: it's a wide net

__all__ = ["SHAPES", "WHICH", "command"]
