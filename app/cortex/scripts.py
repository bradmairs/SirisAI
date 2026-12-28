"""Home Assistant's own scripts and automations, by name (NEXT_VERSION).

"Run the goodnight script", "trigger the porch automation", "turn off the hall motion automation", "what scripts do I
have?". The ones SirisAI made are app/cortex/schedules.py's and plans.py's, which are asked
first: those can also be skipped for a day or moved.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex.instant import Instant, _count, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan, Question

_PLEASE = r"^(?:please |can you |could you )*"
_RUN = re.compile(rf"{_PLEASE}(?:run|start|trigger|fire|execute|set off|do) (?:the |my )?(?P<n>[\w' \-]+?) (?P<kind>script|automation)(?: now)?(?: please)?[.!?]*$", re.I)
_BARE = re.compile(rf"{_PLEASE}run (?:the |my )?(?P<n>[\w' \-]{{2,40}}?)(?: now)?(?: please)?[.!?]*$", re.I)
_SWITCH = re.compile(rf"{_PLEASE}(?:(?P<off>turn off|switch off|disable|pause|stop)|(?P<on>turn on|switch on|turn back on|enable|resume|unpause)) (?:the |my )?(?P<n>[\w' \-]+?) (?P<kind>script|automation)(?P<back> back on| on| off)?(?: please)?[.!?]*$", re.I)
_SPLIT = re.compile(rf"{_PLEASE}(?:turn|switch) (?:the |my )?(?P<n>[\w' \-]+?) (?P<kind>automation|script) (?P<way>off|on|back on)(?: please)?[.!?]*$", re.I)
_LIST = _rx(r"(?:what|which) (?P<kind>automations?|scripts?) (?:do i have|have i got|are there|does home assistant have|are)(?: in home assistant)?|(?:list|show me) (?:all )?(?:my |the )?(?P<kind2>automations|scripts)(?: in home assistant)?|how many (?P<kind3>automations|scripts) (?:do i have|have i got|are there)(?: in home assistant)?")


def _every(siris: "SirisAI", kind: str) -> list[dict[str, Any]]:
    from app.cortex import clarify

    return [s for s in clarify.states(siris) if s["entity_id"].startswith(f"{kind}.")]


def _find(siris: "SirisAI", kind: str, name: str) -> "list[dict[str, Any]]":
    """The ones it could be: that name exactly, or the ones with all of its words."""
    from app.cortex import clarify

    said = {clarify._stem(w) for w in clarify._words(name)}  # noqa: SLF001
    named = [(s, {clarify._stem(w) for w in clarify._words(clarify.label(s))}) for s in _every(siris, kind)]  # noqa: SLF001
    exact = [s for s, words in named if said and words == said]
    return exact or [s for s, words in named if said and said <= words]


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan, Question

    if siris.tools.get("home_assistant_call_service") is None:
        return None
    m = _RUN.match(text)
    way = "run"
    if m is None:
        for shape in (_SPLIT, _SWITCH):
            if m := shape.match(text):
                said = m.groupdict()
                way = "on" if said.get("on") or "on" in (said.get("way") or said.get("back") or "") else "off"
                break
    if m is not None:
        kind, name = m.group("kind").lower(), m.group("n")
    elif m := _BARE.match(text):
        kind, name = "script", m.group("n")   # "run movie time": only when that's the whole name of one
    else:
        return None
    found = _find(siris, kind, name)
    if _BARE is m.re:
        words = {clarify._stem(w) for w in clarify._words(name)}  # noqa: SLF001
        found = [s for s in found if {clarify._stem(w) for w in clarify._words(clarify.label(s))} == words]  # noqa: SLF001
    if not found or len(found) > 4:
        return None

    def plan(s: dict[str, Any]) -> QuickPlan:
        label = clarify.label(s)
        if kind == "script":
            service, reply = ("turn_off", f"Okay, {label} has stopped.") if way == "off" else ("turn_on", f"Okay, {label} is running.")
        else:
            service, reply = {"run": ("trigger", f"Okay, {label} is running."), "on": ("turn_on", f"Done, the {label} automation is on."), "off": ("turn_off", f"Done, the {label} automation is off. It won't run until you turn it back on.")}[way]
        return QuickPlan("home_assistant_call_service", {"domain": kind, "service": service, "entity_id": s["entity_id"]}, reply)

    if len(found) == 1:
        return plan(found[0])
    return Question([clarify.Option(clarify.label(s), p.tool, p.arguments, p.reply) for s in found for p in (plan(s),)])


def _allowed(siris: "SirisAI") -> bool:
    return not guest.is_on(siris) and _asks(siris, "home_assistant_get_state")


def _list(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    kind = (m.group("kind") or m.group("kind2") or m.group("kind3")).lower().rstrip("s")
    if not _allowed(siris):
        return None
    if kind == "automation" and "home assistant" not in m.string.lower() and "how many" not in m.string.lower():
        from app.cortex import plans

        if plans.everything(siris):
            return None   # the ones it set up for you, with their times
    rows = _every(siris, kind)
    off = [s for s in rows if s.get("state") == "off"] if kind == "automation" else []

    def say() -> str:
        if not rows:
            return f"There are no {kind}s in Home Assistant."
        names = sorted((clarify.label(s) for s in rows), key=str.lower)
        return f"{_count(len(rows), kind)}{f', {len(off)} turned off' if off else ''}: {_some(names, 10)}."

    return Instant([], say)


SHAPES = [("which there are", _LIST, _list)]
