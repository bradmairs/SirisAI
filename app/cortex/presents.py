"""Gifts and the usual shopping, without the model (NEXT_VERSION): app/people/gifts.py and app/household/usuals.py.

"Gift idea for Jo: a cookbook", "what can I get Jo?", "what did I give Jo last year?"; "what am I running low on?", "how
often do I buy milk?", "add the usual to the shopping list".
"""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _join, _Miss, _now, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

_ONE_NAME = r"[a-z](?:[a-z\-]|'(?!s\b))+"
_NOT_A_NAME = r"(?:for|as|a|an|the|some|two|last|before|in|gift|present|birthday|christmas|would|might|maybe|is|really|love|like|want|his|her|their|my|our|new|tickets|this|when|to|at|on|if)\b"
_WHO = rf"(?:my |our )?(?P<{{0}}>{_ONE_NAME}(?: (?!{_NOT_A_NAME}){_ONE_NAME})?)"
_THEIR = r"(?:their|his|her|the|my|our)"
_FOR = rf"(?P<for>(?:{_THEIR} )?(?:birthday|anniversary|wedding|graduation|housewarming)|christmas|(?:mother|father|valentine)(?:'s|s) day|easter)"
_IDEA = re.compile(rf"^(?:(?:add|save|note|remember) )?(?:a |an |another )?(?:(?:birthday|christmas) )?(?:gift|present)(?: idea)? for (?i:{_WHO.format('n')})(?::| -|,| is| would be|:? maybe) (?P<what>.+)$"
                   rf"|^(?:add|save|note|put) (?P<what2>.+?) (?:to|on|in|as) (?:my |the |a )?(?i:{_WHO.format('n2')})(?:'s)? (?:gift|present) (?:ideas?|list)$"
                   rf"|^(?:add|save|note) (?P<what4>.+?) as a (?:gift|present)(?: idea)? for (?i:{_WHO.format('n4')})$"
                   rf"|^(?i:{_WHO.format('n3')}) (?:would|'d|might) (?:really )?(?:love|like|enjoy) (?P<what3>(?:a|an|some|the|new|tickets) .+?)(?: (?:for {_FOR}|as a (?:gift|present)))?$", re.I)
_GIVEN = re.compile(rf"^(?:i|we)(?:'ve| have)? (?:got|gave|given|bought) (?i:{_WHO.format('n')}) (?P<what>(?:a|an|some|the|two|tickets|new|his|her|their) .+?|[a-z]+) (?:for {_FOR}|as a (?:gift|present))(?P<y> last year)?$", re.I)
_DROP = re.compile(rf"^(?:remove|delete|forget|take) (?P<what>.+?) (?:from|off|as|on) (?i:{_WHO.format('n')})(?:'s)? (?:gift|present) (?:ideas?|list)$", re.I)
_IDEAS = _rx(rf"(?:what|which)(?: (?:gift|present))? (?:can|should|could|do|will|might) (?:i|we) (?:get|buy|give) {_WHO.format('n')}(?: {_FOR})?(?: for (?:{_THEIR} )?(?:birthday|christmas|anniversary))?"
             rf"|(?:(?:do you have |have you got |are there |give me |show me |what are )?(?:any |my |the |some )?)?(?:gift|present|birthday|christmas)(?: gift| present)? ideas? (?:for|do i have for|have i got for) {_WHO.format('n2')}|what are {_WHO.format('n3')}'s (?:gift|present) ideas"
             rf"|what (?:does|would|might) {_WHO.format('n4')} (?:want|like) for (?:{_THEIR} birthday|christmas)")
_GAVE = _rx(rf"what (?:did|have) (?:i|we) (?:give|get|buy|given|got|bought) {_WHO.format('n')}(?: (?:for (?:{_THEIR} )?(?P<o>birthday|christmas|anniversary)|last (?P<l>year|christmas|birthday)|before|in the past|as a (?:gift|present)))+"
            rf"|what (?:have|did) (?:i|we) (?:ever )?(?:given|give) {_WHO.format('n2')}")
_NOBODY = frozenset("me us you my our your him her them it that this everyone everybody someone anyone somebody people lunch dinner breakfast tea bed work home rid that today tonight tomorrow the a an some more any".split())


def _name(m: re.Match[str]) -> str | None:
    said = next((v for k, v in m.groupdict().items() if re.fullmatch(r"n\d?", k) and v), "").strip()
    return said if said and not set(said.lower().split()) & _NOBODY else None


def _occasion(m: re.Match[str]) -> str:
    said = (m.groupdict().get("for") or "").lower()
    return "Christmas" if said == "christmas" else said


def _known(siris: "SirisAI", name: str) -> bool:
    """Someone it has heard of: "the dog would like a walk" isn't an idea for a present."""
    from app.cortex import clarify
    from app.people import gifts, service

    first = name.lower().split()[0]
    if gifts.of(siris, name)["ideas"] or gifts.of(siris, name)["given"] or any(p["name"].lower().split()[0] == first for p in service.everyone(siris)):
        return True
    try:
        return any(s["entity_id"].startswith("person.") and clarify.label(s).lower().split()[0] == first for s in clarify.states(siris))
    except Exception:  # noqa: BLE001 - Home Assistant is away
        return False


def command(siris: "SirisAI", text: str) -> "QuickPlan | Several | None":
    from app.cortex.quick import QuickPlan
    from app.household import own_lists as lists

    text = " ".join(text.replace("\u2019", "'").split()).strip(" .!")
    if siris.tools.get("people_gifts") is not None and not text.endswith("?"):
        for shape, action in ((_GIVEN, "given"), (_IDEA, "idea"), (_DROP, "forget")):
            m = shape.match(text)
            name = _name(m) if m else None
            if m is None or name is None:
                continue
            if m.groupdict().get("n3") and not (_known(siris, name) and not re.search(r"\b(?:to|if|when|on|off|up|down|walk|call|text|word|chat|lift|hand|drink|coffee|break)\b", m.group("what3"), re.I)):
                return None
            if lists.find(siris, f"{name}'s gift") is not None:
                return None   # a list of your own that's called that already
            what = next(v for k, v in m.groupdict().items() if k.startswith("what") and v)
            more: dict[str, Any] = {"occasion": o} if (o := _occasion(m)) and action == "given" else {}
            if action == "given" and m.group("y"):
                more["on"] = _now(siris).date().replace(year=_now(siris).year - 1, day=min(_now(siris).day, 28)).isoformat()
            return QuickPlan("people_gifts", {"action": action, "name": name, "what": what, **more}, None)
    return _add_usual(siris, text)


def _ideas(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.people import gifts

    if (name := _name(m)) is None:
        return None
    to = gifts.who(name)

    def say(found: Any) -> str:
        parts = [f"Your ideas for {to}: {_some(found['ideas'], 8)}."] if found["ideas"] else []
        if found.get("from_notes"):
            parts.append(f"From your notes: {'; '.join(str(n).rstrip('. ') for n in found['from_notes'][:3])}.")
        if found["given"]:
            parts.append(f"You've given them {_join([g['what'] for g in found['given'][:3]])}.")
        return " ".join(parts) if parts else f"I don't have any ideas for {to} yet. When you think of one, say \"gift idea for {to}\" and what it is."

    return Instant([("people_gifts", {"name": name})], say)


def _gave(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.people import gifts

    if (name := _name(m)) is None:
        return None
    to, year = gifts.who(name), _now(siris).year
    wanted = (m.group("o") or (m.group("l") if m.group("l") in ("christmas", "birthday") else "") or "").lower()

    def say(found: Any) -> str:
        rows = [g for g in found["given"] if (not wanted or wanted in str(g["for"]).lower()) and (m.group("l") != "year" or str(g["on"]).startswith(str(year - 1)))]
        if not rows:
            return f"I don't have that. Tell me when you give {to} something, like \"I gave {to} a scarf for Christmas\", and I'll know next time."
        def one(g: dict[str, Any]) -> str:
            on, occasion = date.fromisoformat(g["on"]), re.sub(r"^(?:my|our|the|his|her) ", "their ", g["for"])
            return f"{g['what']} for Christmas {on.year}" if occasion == "Christmas" else f"{g['what']} for {occasion} in {on.year}" if occasion else f"{g['what']} in {on:%B %Y}"

        said = [one(g) for g in rows[:4]]
        return f"You gave {to} {_join(said)}."

    return Instant([("people_gifts", {"name": name})], say)


# ---- the usual shopping ----

_LIST = r"(?:the |my |our )?(?:shopping|grocery|groceries)(?: list)?"
_LOW = _rx(rf"what (?:am i|are we|might i be|might we be) (?:probably |likely )?(?:running (?:low on|out of|short of)|low on|(?:nearly |almost )?out of|due (?:for|to buy))|(?:what|anything|is there anything) (?:have i |have we |i've |i'm |we're |am i |are we )?(?:forgotten|forgetting|missing|missed) (?:on|from|off) {_LIST}"
           rf"|(?:am i|are we|have i|have we) (?:forgetting|missing|forgotten|missed|running low on) anything(?: (?:on|from|off) {_LIST})?|(?:am i|are we) (?:running )?(?:low on|out of|running out of) anything|what(?:'s| is) missing from {_LIST}|what else (?:do|should|might) (?:i|we) (?:need|get|buy)(?: (?:from|at) the (?:shops?|supermarket))?")
_USUAL = _rx(r"what do (?:i|we) (?:usually|normally|always|regularly) (?:buy|get)(?: (?:from|at) the (?:shops?|supermarket))?|what(?:'s| is|'s in| is in) (?:my|our|the) usual (?:shop|shopping)(?: list)?|what are (?:my|our) (?:usuals|staples|regulars)")
_ONE = _rx(r"(?:how often|(?P<last>when)) (?:do|did|have) (?:i|we) (?:last )?(?:buy|bought|get) (?P<x>[\w' \-]{2,40}?)(?: last)?")
_ADD_USUAL = re.compile(rf"^(?:add|put) (?:in )?(?:the |my |our )?(?:usuals?|usual (?:things|stuff|items|shopping|groceries|shop)|regulars|what(?:'s| is|ever is|ever's| i'm| we're) (?:running )?low(?: on)?)(?: (?:to|on|onto) {_LIST})?$", re.I)


def _steps(siris: "SirisAI", rows: list[dict[str, Any]]) -> tuple[list[Any], str]:
    from app.cortex import jot
    from app.cortex.quick import QuickPlan
    from app.household import usuals

    entity = usuals._the_list(siris)  # noqa: SLF001
    if entity is None or not rows or siris.tools.get("home_assistant_add_todo_item") is None:
        return [], ""
    where = jot.the_list(siris, "shopping")
    names = [str(r["name"]) for r in rows[:12]]
    label = jot._on_list(where[1]) if where else "the shopping list"  # noqa: SLF001
    said = [_small(n) for n in names]
    steps = [QuickPlan("home_assistant_add_todo_item", {"item": n[0].upper() + n[1:], "list_name": entity}, " " if i else f"Added {_join(said)} to {label}.") for i, n in enumerate(names)]
    return steps, label


def _small(name: str) -> str:
    return name if name.isupper() or re.search(r"\b[A-Z]\w+ [A-Z]", name) else name[0].lower() + name[1:]


def _add_usual(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan
    from app.household import usuals

    if siris.tools.get("shopping_usuals") is None or not _ADD_USUAL.match(text) or usuals._the_list(siris) is None:  # noqa: SLF001
        return None
    found = usuals.report(siris)
    steps, _ = _steps(siris, found["due"])
    if not steps and not found["usual"]:
        return QuickPlan("shopping_usuals", {}, f"I haven't added anything. {_learning(found)}")
    if not steps:
        return QuickPlan("shopping_usuals", {}, "I haven't added anything: nothing you usually buy is due that isn't on the list already.")
    return steps[0] if len(steps) == 1 else Several(steps)


def _learning(found: dict[str, Any]) -> str:
    return ("I'm still learning what you buy: something needs ticking off the shopping list three times before I know how often you get it."
            + (f" I've seen {found['known']} things bought so far." if found["known"] > 1 else ""))


def _often(days: int) -> str:
    return "every day or two" if days <= 2 else f"every {days} days" if days < 12 else "about every two weeks" if days <= 17 else f"about every {round(days / 7)} weeks" if days < 50 else f"about every {round(days / 30)} months"


def _ago(days: int) -> str:
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago" if days < 21 else f"{round(days / 7)} weeks ago"


def _low(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import usuals

    if siris.tools.get("shopping_usuals") is None or usuals._the_list(siris) is None:  # noqa: SLF001
        return None
    due = usuals.report(siris)["due"]

    def say(found: Any) -> str:
        if not found["usual"]:
            return _learning(found)
        if not found["due"]:
            return "Nothing you usually buy is due, or it's on the list already."
        rows = found["due"]
        said = _join([f"{_small(r['name'])} ({_often(r['every_days'])}, last {_ago(r['days_ago'])})" for r in rows[:5]])
        return f"Going by what you usually buy, probably {said}{f', and {len(rows) - 5} more' if len(rows) > 5 else ''}."

    def offer() -> tuple[list[Any], str]:
        steps, label = _steps(siris, due)
        return steps, f"Shall I add {'it' if len(steps) == 1 else 'them'} to {label}?"

    return Instant([("shopping_usuals", {})], say, offer=offer if due else None)


def _usual(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import usuals

    if usuals._the_list(siris) is None:  # noqa: SLF001
        return None

    def say(found: Any) -> str:
        rows = found["usual"]
        return f"{_some([f'{_small(r["name"])} {_often(r["every_days"])}' for r in rows], 8).capitalize()}." if rows else _learning(found)

    return Instant([("shopping_usuals", {})], say)


def _one(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Only for something it has seen bought: the rest may be in your jobs, or the model's."""
    from app.household import usuals

    if not usuals.report(siris, m.group("x"))["found"]:
        return None

    def say(r: Any) -> str:
        if not r.get("found"):
            raise _Miss
        last = f"last {_ago(r['days_ago'])}"
        name = r["name"][0].upper() + r["name"][1:]
        return f"{name}: {last}{f', and usually {_often(r["every_days"])}' if r['every_days'] else ''}." if m.group("last") else f"{name}: {_often(r['every_days'])}, {last}." if r["every_days"] else f"{name}: I've only seen it bought {'once' if r['times'] == 1 else 'twice'}, {last}."

    return Instant([("shopping_usuals", {"item": m.group("x")})], say)


SHAPES = [("gift ideas", _IDEAS, _ideas), ("gave", _GAVE, _gave), ("running low", _LOW, _low), ("usual shopping", _USUAL, _usual), ("buy one", _ONE, _one)]

__all__ = ["SHAPES", "command"]
