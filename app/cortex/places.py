"""Saying where places are, and when to leave for them (NEXT_VERSION, app/household/places.py): "the airport is at Tullamarine",
"when should I leave to get to the airport by 5?", "what time will I get to Geelong if I leave at 3?"."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

# Places people have one of, so "the gym is in Geelong" can only be saying where it is.
GO_TO = r"(?:airport|gym|office|work|doctor|doctor's|dentist|vet|vet's|school|kinder|childcare|station|train station|shops?|supermarket|beach|pool|hospital|library|church|club|clinic|physio|chemist|pharmacy|hairdresser|barber|cinema|golf course|tip|" \
        r"(?:[\w'\-]+ )?(?:site|depot|warehouse)|holiday house|[a-z]+'s(?: (?:place|house|school|work|office))?)"
_ONE = re.compile(rf"^(?:the|my|our) {GO_TO}$|^[a-z]+'s(?: (?:place|house|school|work|office))?$", re.I)
_SAVE = re.compile(r"^(?:save|remember|set|store|add)(?: that)? (?:where )?(?P<n>(?:the |my |our )?[\w' \-]{2,40}?) (?:is at|is in|is on|as|at) (?P<w>.+)$", re.I)
_IS_AT = re.compile(rf"^(?P<n>(?:the|my|our) {GO_TO}|[a-z]+'s (?:place|house|school|work|office)) (?:is|'s) (?:at|in|on|near) (?P<w>(?!the |my |a )[\w', /\-]+)$", re.I)
_TOLD = re.compile(r"^(?:it(?:'s| is)|that(?:'s| is)) (?:at|in|on|near) (?P<w>[\w', /\-]+)$|^(?:at|in|on) (?P<w2>[\w', /\-]+)$", re.I)
_FORGET = re.compile(r"^forget where (?P<n>.+?) is$|^(?:delete|remove|forget) the place (?P<n2>.+)$", re.I)
_ALL = _rx(r"what places (?:do you know|have i (?:saved|told you(?: about)?))|(?:show me |list )?my (?:saved )?places")
_WHERE = _rx(r"where(?:'s| is) (?P<n>(?:the|my|our) [\w' ]+?|[a-z]+'s (?:place|house|school|work|office))")

_AT = r"(?P<{0}>\d{{1,2}}(?:[:.]\d\d)? ?(?:[ap]\.?m\.?)?|noon|midday|midnight)"
_P = r"(?P<{0}>(?:(?:the|my|our) )?[\w'][\w', \-]*?)"
_LEAVE = _rx(rf"(?:when|what time) (?:should|do|must|would|will|shall) (?:i|we) (?:need to |have to |want to )?(?:leave|go|set off|head off|head out)(?: home| here)? (?:(?:to|so i can|if i want to|if i have to|if i need to|in order to) (?:get to|be at|be in|make it to|arrive at|arrive in|reach|get) |for )?{_P.format('p')} (?:by|for|at|before) {_AT.format('t')}"
             rf"|(?:when|what time) (?:should|do|must|would) (?:i|we) (?:need to |have to )?(?:leave|go|set off) (?:to )?(?:be|get|arrive) (?:in|to|at) {_P.format('p2')} (?:by|for|at|before) {_AT.format('t2')}")
_ARRIVE = _rx(rf"(?:when|what time) (?:will|would|do) (?:i|we) (?:get|be|arrive) (?:to|in|at) {_P.format('p')} if (?:i|we) (?:leave|left|go|set off)(?: (?:now|right now|at {_AT.format('t')}|in (?P<m>\d+) minutes))?")


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan
    from app.household import places

    if siris.tools.get("my_places") is None:
        return None
    text = " ".join(text.replace("\u2019", "'").split()).strip(" .!?")
    if waiting := places.asked(siris):
        from app.meetings import leave

        m = _TOLD.match(text)
        where = (m.group("w") or m.group("w2")) if m else text if leave._STREET.match(text) else None  # noqa: SLF001
        if where and not re.fullmatch(r"(?:\d+|an?|half|the|my|a few)\b.{0,20}", where, re.I) or where and leave._STREET.search(where):  # noqa: SLF001
            return QuickPlan("my_places", {"action": "save", "name": waiting, "where": where}, None)   # not "in 5 minutes"
    if m := _FORGET.match(text):
        name = m.group("n") or m.group("n2")
        return QuickPlan("my_places", {"action": "forget", "name": name}, None) if places.plain(name) in places.known(siris) else None
    m = _IS_AT.match(text) or ((s := _SAVE.match(text)) and _ONE.match(s.group("n")) and s or None)
    if m is None or len(m.group("w").split()) > 10 or re.search(r"\b(?:drawer|cupboard|box|bag|car|kitchen|garage|bedroom|closed|minutes?|hours?|o'clock|\d ?[ap]m|(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|today)\b", m.group("w"), re.I) or re.fullmatch(r"[\d:.]+", m.group("w")):
        return None   # an appointment's time, or where a thing is kept
    return QuickPlan("my_places", {"action": "save", "name": m.group("n"), "where": m.group("w")}, None)


def _time(siris: "SirisAI", said: str) -> datetime | None:
    """The next one: "5" said at two in the afternoon is five this afternoon."""
    now, said = _now(siris), said.lower().replace(".", ":").strip(": ")
    if said in ("noon", "midday", "midnight"):
        at = now.replace(hour=0 if said == "midnight" else 12, minute=0, second=0, microsecond=0)
        return at if at > now else at + timedelta(days=1)
    m = re.match(r"(\d{1,2})(?::(\d\d))? ?([ap])?", said)
    if m is None or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        return None
    hour, half = int(m.group(1)), m.group(3)
    hours = [hour % 12 + (12 if half == "p" else 0)] if half else [hour] if hour > 12 or hour == 0 else [hour % 12, hour % 12 + 12]
    day = now.replace(minute=int(m.group(2) or 0), second=0, microsecond=0)
    return min(at for h in hours for d in (0, 1) if (at := (day + timedelta(days=d)).replace(hour=h)) > now)


def _group(m: re.Match[str], stem: str) -> str | None:
    return next((v for k, v in m.groupdict().items() if k.rstrip("0123456789") == stem and v), None)


def _unknown(siris: "SirisAI", to: str) -> Instant | None:
    """A place there's only one of, that it hasn't been told about."""
    from app.household import places

    if not _ONE.match(to) or siris.tools.get("my_places") is None:
        return None

    def say() -> str:
        places.ask(siris, to)
        whose = to if not to.lower().startswith("my ") else f"your {to[3:]}"
        return f"I don't know where {whose} is. Tell me the suburb or the address, like \"it's in Geelong\", and I'll remember."

    return Instant([], say)


def _goes(siris: "SirisAI", to: str) -> tuple[bool, Instant | None]:
    """(whether the way there can be worked out, what to say instead)."""
    from app.cortex import phones
    from app.household import getting_there

    if not phones._has(siris, "trip_time"):  # noqa: SLF001
        return False, None
    try:
        found = getting_there.anywhere(siris, phones._states(siris), to)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - the place lookup isn't answering
        return False, None
    if found is None:
        return False, _unknown(siris, to)
    return True, phones._nobody_picked(siris)  # noqa: SLF001


def _how(siris: "SirisAI", found: dict[str, Any], leaving_later: bool) -> str:
    if not found["traffic"]:
        return " That's a rough guess from the distance."
    return " That's with the traffic as it is now." if leaving_later else ""


def _cant(found: dict[str, Any], where: str) -> str | None:
    if found["there"]:
        return "You're home already." if where == "home" else f"You're at {where} already."
    if found["km"] is None:
        return "I can't tell where you are: your phone isn't sharing its location with Home Assistant."
    if found["minutes"] is None:
        return f"{where[0].upper()}{where[1:]} is too far to drive to."
    return None


def _leave(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex.phones import _long

    to, by = _group(m, "p") or "", _time(siris, _group(m, "t") or "")
    ok, instead = _goes(siris, to)
    if by is None or not ok or instead:
        return instead if by is not None else None

    def say(found: Any) -> str:
        if cant := _cant(found, found["to"]):
            return cant
        now, extra = _now(siris), siris.settings.leave_by_extra_minutes
        go = by - timedelta(minutes=found["minutes"] + extra)
        spare = f", plus {extra} to spare" if extra else ""
        if go <= now:
            return f"Now: it's {_long(found['minutes'])} to {found['to']}, so you'd be there about {_clock(now + timedelta(minutes=found['minutes']))}.{_how(siris, found, False)}"
        return f"Leave by {_clock(go)} to get to {found['to']} by {_clock(by)}{'' if by.date() == now.date() else ' tomorrow'}. It's {_long(found['minutes'])} by car{spare}.{_how(siris, found, go - now > timedelta(minutes=30))}"

    return Instant([("trip_time", {"to": to})], say)


def _arrive(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex.phones import _long

    to, now = m.group("p"), _now(siris)
    go = _time(siris, m.group("t")) if m.group("t") else now + timedelta(minutes=int(m.group("m") or 0))
    ok, instead = _goes(siris, to)
    if go is None or not ok or instead:
        return instead if go is not None else None

    def say(found: Any) -> str:
        if cant := _cant(found, found["to"]):
            return cant
        return f"About {_clock(go + timedelta(minutes=found['minutes']))}: it's {_long(found['minutes'])} to {found['to']}.{_how(siris, found, go - now > timedelta(minutes=30))}"

    return Instant([("trip_time", {"to": to})], say)


def _where(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import places

    row = places.known(siris).get(places.plain(m.group("n")))
    if row is None:
        return None
    return Instant([("my_places", {"action": "all"})], lambda _: f"{'At' if row['address'] else 'In'} {row['where']}.")


SHAPES = [("leave by", _LEAVE, _leave), ("arrive", _ARRIVE, _arrive), ("places", _ALL, lambda s, m: Instant([("my_places", {"action": "all"})], lambda r: r["message"])), ("where place", _WHERE, _where)]
