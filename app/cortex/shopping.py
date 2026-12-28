"""Doing the shopping, without the model (4.136.0, app/household/shop.py).

"I'm at the shops." "Got them." "They didn't have any bananas." "Next." "What do I need from the freezer?" "I got everything
except the milk." "Move the screws to the Bunnings list." "What did I buy last week?"
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _day, _last_said, _Miss, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex import later
    from app.cortex.quick import QuickPlan

_LIST = r"(?:the |my |our )?(?:shopping|grocer(?:y|ies))(?: list)?"
_SHOPS = r"(?:the )?(?:shops?|supermarket|grocery store|woolies|woolworths|coles|aldi|iga)"
_START = re.compile(rf"^(?:(?:i'm|i am|we're|we are)(?: now)? (?:at|in) {_SHOPS}(?: now)?|(?:i'm|we're) (?:doing|about to do) the (?:food )?shopping|(?:let's |help me )?(?:start|do|go) (?:the )?(?:food |grocery )?shopping(?: with me)?|"
                    rf"(?:let's )?(?:go|run|step|take me|walk me|talk me) through {_LIST}(?: with me)?)$", re.I)
_GOT = re.compile(r"^(?:(?:i |we |i've |we've )?(?:got|have|found) (?:them|it|those|that|all of (?:them|it|those)|both|both of them|them all|it all|all)|yes|yep|yeah|yup|done|tick|(?:all )?(?:in|done)|sorted|ok(?:ay)?)(?:,? (?:next|thanks|siris))*$", re.I)
_NEXT = re.compile(r"^(?:next(?: (?:section|aisle|one|bit|lot))?|skip(?: (?:it|that|them|those|this|this (?:section|aisle)))?|(?:move|keep going|go) on|no|nope|nah|not yet|later|(?:i )?(?:didn't|couldn't) (?:get|find) (?:any|them|it|any of (?:them|it|those))|(?:they )?(?:didn't|don't) have (?:any|them|it|any of (?:them|it|those)))$", re.I)
_AGAIN = re.compile(r"^(?:what|say that again|repeat(?: that)?|what was that|again|pardon|sorry|what(?:'s| is| are) (?:in )?this (?:section|aisle)|where (?:was i|were we)|what(?:'s| is) next)$", re.I)
_STOP = re.compile(r"^(?:stop(?: there| shopping)?|that's (?:enough|all|it|everything)(?: for now)?|i'm (?:done|finished)(?: shopping)?|(?:i've )?finished(?: shopping)?|never mind|leave it there)$", re.I)
_BUT = r"(?:except(?: for)?|but(?: not)?|apart from|besides|other than|bar|minus)"
_ALL_BUT = re.compile(rf"^(?:(?:i|we)(?:'ve| have)? )?(?:just )?(?:got|bought|found|picked up|have) (?:everything|it all|them all|all of (?:it|them)|the (?:lot|rest)|all)(?: (?:on|from|off) {_LIST})?,? {_BUT} (?P<x>.+)$|^all {_BUT} (?P<x2>.+)$|^everything {_BUT} (?P<x3>.+)$", re.I)
_NOT = re.compile(rf"^(?:they're (?:all )?(?:out of|sold out of)|(?:they|the shop|{_SHOPS}) (?:didn't have|don't have|had no|have no|(?:was|were|are|is) out of|(?:has|have)n't got)|(?:i |we )?(?:couldn't|can't|didn't) (?:find|get)|there (?:was|were|is|are|'s) no|no) (?:any |the )?(?P<x>.+)$|^(?:the )?(?P<x2>[\w' \-]+?) (?:is|are|was|were) (?:sold out|out of stock|not there)$", re.I)
_ONLY = re.compile(r"^(?:(?:i |we |i've |we've )?(?:only |just )*(?:got|found|picked up|grabbed) (?:only |just )?|(?:only|just) )(?:the )?(?P<x>.+)$", re.I)
_MOVE = re.compile(rf"^(?:move|shift|put|switch|swap) (?:the |my )?(?P<x>.+?) (?:from |off )?(?P<from>{_LIST} )?(?:to|onto|over to|on) (?:the |my |our )?(?P<to>[\w'&\- ]+?) list$", re.I)
_OFF = re.compile(rf"^(?:take|remove|delete|scratch) (?:the )?(?P<x>.+?) (?:off|from)(?: of)? (?P<l>{_LIST}|the list)$|^(?:take|remove) off (?:the )?(?P<x2>.+?) from {_LIST}$", re.I)
_DONT = re.compile(rf"^(?:(?:i|we) don't (?:need|want) (?:any )?(?P<x>[\w' \-]+?)(?: any ?more| after all| now)|don't (?:buy|get) (?:any |the )?(?P<x2>[\w' \-]+?))$", re.I)
_PLACE = re.compile(r"^(?!what|where|which|is |are |do )(?:put |list )?(?:the )?(?P<x>[\w' \-]+?) (?:goes|go|belongs|belong|is|are)?(?: kept| found)? ?(?:under|in|with) (?:the )?(?P<s>[\w' \-&]+?) (?:section|aisle|department)(?: (?:of|on|in) (?:the )?(?:shop|shopping list|supermarket))?$", re.I)
_WHAT_LEFT = re.compile(r"^(?:what(?:'s| is) (?:still )?left|what else(?: is there| do i need)?|(?:read|show) (?:it|them|me)(?: all)?(?: out| again)?|what (?:did i miss|am i missing|haven't i got)|anything else)$", re.I)
_IT = frozenset("it that this them those these all everything nothing anything none one ones".split())


_DAY = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b")


def _things(said: str) -> list[str]:
    from app.cortex import jot

    out = [re.sub(r"^(?:the|any|my|our) ", "", i.strip(), flags=re.I) for part in re.split(r" or ", said) for i in jot.items(part)]
    return out if 0 < len(out) <= 15 and not {o.lower() for o in out} & _IT else []


def _on_it(siris: "SirisAI", things: list[str]) -> bool:
    """Every one is on the shopping list, and each is one thing there."""
    from app.household import shop

    names = [str(r["summary"]) for r in shop.waiting(siris)]
    return bool(things) and all(len(shop.named(names, t)) == 1 for t in things)


def _asked(siris: "SirisAI", conversation_id: str | None) -> bool:
    """The last thing said here was the section's question: "yes" after anything else is an answer to something else."""
    from app.household import shop

    now = shop.trip(siris)
    if now is not None and conversation_id:   # NEXT_VERSION: "what's left?" in the middle doesn't lose the place
        said = [str(m.get("content") or "") for m in siris.conversation.get_messages(conversation_id)[-12:] if m["role"] == "user"][-2:]
        if any(_WHAT_LEFT.match(s.strip(" .!?")) for s in said):
            return True
    return now is not None and (conversation_id is None or (_last_said(siris, conversation_id) or "").rstrip().endswith(f"{now['line'].split(': ', 1)[1]}?"))


_JUST_ADD = re.compile(r"^(?:oh |and |also |plus )*add (?P<x>(?!.*\b(?:to|on|in|onto|at|for|minutes?|hours?)\b)[a-z][\w' ,\-]{1,60}?)(?: (?:too|as well))?$", re.I)


def command(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | later.Several | None":
    from app.cortex.quick import QuickPlan
    from app.household import own_lists, shop, usuals

    if siris.tools.get("shopping_trip") is None or getattr(siris, "_home_assistant_client", None) is None:
        return None

    def do(action: str, **more: Any) -> QuickPlan:
        return QuickPlan("shopping_trip", {"action": action, **{k: v for k, v in more.items() if v}}, None)

    text = " ".join(text.replace("\u2019", "'").split()).strip(" .!?,")
    if _START.match(text):
        return do("start") if usuals._the_list(siris) else None  # noqa: SLF001
    if (m := _JUST_ADD.match(text)) and (shop.trip(siris) or shop.just_over(siris) is not None) and usuals._the_list(siris):  # noqa: SLF001
        from app.cortex import jot

        return jot._add(siris, f"add {m.group('x')} to the shopping list")  # noqa: SLF001
    if (left := shop.just_over(siris)) is not None:   # NEXT_VERSION: "that's the lot, except milk", and the shopper's still there
        from app.cortex import jot, later

        ended = "That's the lot" in (_last_said(siris, conversation_id) or "")
        if _WHAT_LEFT.match(text) or ended and _NEXT.match(text) and re.match(r"next|skip|keep|go on", text, re.I):   # not the song
            return do("by_section")
        # The list is only looked at for "got it": this runs before every command, and the house may not be answering.
        many = bool(re.search(r"\b(?:them|those|both|all)\b", text, re.I))
        on = [n for n in left if _on_it(siris, [n])] if left and _GOT.match(text) and (many or ended and len(left) == 1) and usuals._the_list(siris) else []  # noqa: SLF001
        if on:
            steps = [jot._tick(siris, f"tick {n} off the shopping list") for n in on]  # noqa: SLF001
            if all(steps):
                return steps[0] if len(steps) == 1 else later.Several(steps, f"Ticked off {shop.join(on)}.")
    if shop.trip(siris) is not None:
        if _WHAT_LEFT.match(text):
            return do("by_section")
        asked = _asked(siris, conversation_id)
        if asked:
            for shape, how in ((_GOT, "got"), (_NEXT, "skip"), (_AGAIN, "again"), (_STOP, "stop")):
                if shape.match(text):
                    return do(how)
        here = shop.trip(siris) or {}
        for shape, how in ((_ALL_BUT, "got"), (_NOT, "got"), (_ONLY, "only")):
            m = shape.match(text)
            said = _things(next((g for g in m.groups() if g), "")) if m else []
            if said and all(len(shop.named(list(here.get("asked") or []), s)) == 1 for s in said):
                if shape is _NOT and len(here["asked"]) == len(said):
                    return do("skip")
                return do(how, items=said)
            if said and shape is not _ALL_BUT and _on_it(siris, said):   # from another section
                return do("only" if shape is _ONLY else "skip", items=said)
        if m := re.match(r"^(?:next|skip|got them|next section|next aisle)$", text, re.I):   # said later on, with something else in between
            return do("again") if not asked and re.search(r"section|aisle", text, re.I) else None
    if m := _ALL_BUT.match(text):
        said = _things(m.group("x") or m.group("x2") or m.group("x3"))
        return do("all_but", items=said) if m.group("x") and usuals._the_list(siris) and _on_it(siris, said) else None  # noqa: SLF001
    if m := _MOVE.match(text):
        said, to = _things(m.group("x")), m.group("to")
        if not said or re.search(r"to[- ]?do|task|reminder|watch|play", to, re.I) or usuals._the_list(siris) is None:  # noqa: SLF001
            return None
        if re.fullmatch(r"(?:shopping|grocer(?:y|ies))", to, re.I):
            return do("move", items=said, to="shopping") if text.lower().startswith(("move", "shift", "switch", "swap")) and own_lists.every(siris) else None
        known = own_lists.find(siris, to) is not None or _other(siris, to)
        return do("move", items=said, to=to) if known and _on_it(siris, said) and (m.group("from") or not text.lower().startswith("put")) else None
    if m := _OFF.match(text):
        said = _things(m.group("x") or m.group("x2"))
        if (m.group("l") or "").lower() == "the list" and (mine := own_lists.current(siris, timedelta(minutes=5))) is not None:
            texts = [i["text"] for i in own_lists.every(siris)[mine["id"]]["items"]]
            if any(shop.named(texts, s) for s in said):
                return None   # it's on the list that was just talked about
        return do("take_off", items=said) if usuals._the_list(siris) and _on_it(siris, said) else None  # noqa: SLF001
    if m := _DONT.match(text):
        said = _things(m.group("x") or m.group("x2"))
        return do("take_off", items=said) if usuals._the_list(siris) and _on_it(siris, said) else None  # noqa: SLF001
    if m := _PLACE.match(text):
        from app.household import aisles

        said = _things(m.group("x"))
        return do("place", items=said, section=m.group("s")) if said and aisles.called(m.group("s")) else None
    return None


def _other(siris: "SirisAI", name: str) -> bool:
    from app.cortex import jot

    return jot.the_list(siris, name) is not None


# ---- asking about it ----

_SORTED = _rx(rf"(?:what(?:'s| is) on|read(?: me)?|show me|give me|sort|order|split(?: up)?) {_LIST} (?:by (?:section|aisle|department)|in (?:shop|aisle|store) order|section by section)|sort {_LIST}|what(?:'s| is) (?:still )?left (?:on {_LIST}|to (?:buy|get)(?: (?:from|at) {_SHOPS})?)|what (?:have|do) (?:i|we) (?:still )?(?:got |have |need )(?:left )?to (?:buy|get)(?: (?:from|at) {_SHOPS})?")
_FROM = _rx(rf"(?:what do (?:i|we) (?:still )?(?:need|have to (?:get|buy))|what(?:'s| is) (?:left|there)|what(?:'s| is)(?: on {_LIST})?|(?:do i need|is there) anything|what else(?: do (?:i|we) need)?) (?:to (?:get|buy) )?(?:from|in|for) (?:the )?(?P<s>[\w' &\-]+?(?: (?:section|aisle|department))?)")
_WHEN = r"(?:last time|today|yesterday|this week|last week|this month|last month|(?:last |on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:at|on|over) the weekend|last weekend|(?:the )?last (?:shop|time (?:i|we) (?:shopped|went shopping|went to the shops)))"
_BOUGHT = _rx(rf"what (?:did (?:i|we) (?:buy|get)|(?:groceries|food|shopping) did (?:i|we) (?:buy|get)) (?:(?:from|at) {_SHOPS} )?(?P<w>{_WHEN})|what did (?:i|we) (?:last )?(?:buy|get) (?:from|at) {_SHOPS}(?: (?P<w2>{_WHEN}))?|what was in (?:my|our|the) last shop|when did (?:i|we) last (?:go shopping|do the shopping|shop)")


def _sorted(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import usuals

    return Instant([("shopping_trip", {"action": "by_section"})], _message) if usuals._the_list(siris) else None  # noqa: SLF001


def _message(found: Any) -> str:
    if not isinstance(found, dict) or not found.get("message"):
        raise _Miss
    return str(found["message"])


def _section(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import aisles, usuals

    name = m.group("s")
    sure = re.search(r"section|aisle|department|shop", m.group(0), re.I) or re.match(r"what do|what else|do i need", re.sub(r"^\W+", "", m.group(0)), re.I)
    if aisles.called(name) is None or not sure or usuals._the_list(siris) is None:  # noqa: SLF001
        return None
    return Instant([("shopping_trip", {"action": "by_section", "section": name})], _message)


def _between(said: str, today: date) -> tuple[date, date] | None:
    said = re.sub(r"^(?:on|at|over) ", "", said.lower().strip())
    monday = today - timedelta(days=today.weekday())
    if said in ("today", "yesterday"):
        on = today - timedelta(days=said == "yesterday")
        return on, on
    if said == "this week":
        return monday, today
    if said == "last week":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if said in ("this month", "last month"):
        first = today.replace(day=1)
        return (first, today) if said == "this month" else ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1))
    if said.endswith("weekend"):
        saturday = monday + timedelta(days=5)
        saturday -= timedelta(days=7 if saturday > today or said.startswith("last") and today >= saturday else 0)
        return saturday, saturday + timedelta(days=1)
    if (day := re.sub(r"^last ", "", said)).endswith("day"):
        n = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun").index(day[:-3])
        on = today - timedelta(days=(today.weekday() - n) % 7 or 7)
        return on, on
    return None   # last time


def _bought(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import shop, usuals

    if usuals._the_list(siris) is None:  # noqa: SLF001
        return None
    said = m.group("w") or m.group("w2") or "last time"
    today = _now(siris).date()
    span = _between(said, today)
    when_only = re.search(r"\bwhen did\b", m.group(0), re.I)

    def say(found: Any) -> str:
        rows = found["days"]
        if not rows:
            if not usuals.on_days(siris):
                return "I don't know yet: I go by what's ticked off the shopping list, and haven't seen anything ticked off."
            when = _DAY.sub(lambda d: d.group(0).capitalize(), re.sub(r"^(?:on|over) ", "", said.lower()))
            return f"Nothing was ticked off the shopping list {'on ' if when[0].isupper() else ''}{when}."
        parts = [f"{(w := _day(date.fromisoformat(r['date']), today))[0].upper()}{w[1:]}: {shop.join(r['items'], 12 if len(rows) < 3 else 7)}" for r in rows[:4]]
        if when_only:
            return f"{parts[0]}."
        return f"{'. '.join(parts)}{f'. And {len(rows) - 4} more days' if len(rows) > 4 else ''}. That's what was ticked off the list."

    args = {"action": "bought", **({"since": span[0].isoformat(), "until": span[1].isoformat()} if span else {})}
    return Instant([("shopping_trip", args)], say)


SHAPES = [("shopping by section", _SORTED, _sorted), ("shopping section", _FROM, _section), ("what was bought", _BOUGHT, _bought)]

__all__ = ["SHAPES", "command"]
