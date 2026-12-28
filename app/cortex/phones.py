"""Phones and the trip home, without the model (4.105.0).

"Find my phone", "tell Sam I'm running late", "what's the battery on my phone?", "how long to get to work?", "how's the
traffic?", "when will Sam be home?". A message is read back and waits for your OK before it's sent.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _Miss, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_WHOSE = r"(?:(?P<mine>my)|(?P<who>[a-z][a-z\-]+)(?:'s|s'))"
_RING = re.compile(rf"^(?:(?:find|ring|call|locate|buzz|ping) {_WHOSE} (?:mobile |cell ?)?(?:phone|mobile|iphone)|(?:help me find|i(?:'ve| have)? (?:lost|can't find)|where(?:'s| is)) (?P<mine2>my) (?:mobile |cell ?)?(?:phone|mobile|iphone)|make (?P<mine3>my) phone ring)$", re.I)
_TELL = re.compile(r"^(?:(?P<verb>tell|text|message|ask|let|remind) (?P<who>[a-z][a-z\-]+)(?P<rest> .+)|send (?:a )?(?:message|text) to (?P<who2>[a-z][a-z\-]+)(?P<rest2> .+)|send (?P<who3>[a-z][a-z\-]+) a (?:message|text)(?P<rest3> .+))$", re.I)
_BATTERY = _rx(rf"(?:what(?:'s| is) the (?:battery|charge)(?: level)? (?:on|of|in) |how (?:much (?:battery|charge) (?:is left (?:on|in)|does)|charged is|full is) ){_WHOSE} (?:phone|mobile|iphone)(?:(?:'s)? battery)?(?: have| got)?(?: left)?"
               r"|what(?:'s| is) (?:(?P<mine2>my)|(?P<who2>[a-z][a-z\-]+)'s) (?:phone|mobile|iphone)(?:'s)? (?:battery|charge)(?: (?:at|level|like))?")
_CHARGING = _rx(rf"(?:is|did i put|have i put) {_WHOSE} (?:phone|mobile|iphone) (?:still )?(?:charging|charged|on charge|plugged in|flat|dead)(?: yet)?")
_PLACE = r"(?:(?:the|my) )?(?P<to>[\w' ]+?)"
_HOW_LONG = _rx(rf"how long (?:(?:will|does|would) it take(?: me)?|(?:is|'s) (?:the|my) (?:drive|trip|commute)|(?:do i|will i) (?:need|have)|is it)?(?: ?to (?:get|drive|go))? ?(?:to |back )?{_PLACE}(?: (?:right now|now|from here|this morning|today|by car))?|how(?:'s| is) (?:my|the) commute(?P<commute>)(?: (?:looking|today|this morning))?")
_HOW_FAR = _rx(rf"how far(?: away)?(?:'s| is| am i from| are we from)(?: it to)? {_PLACE}(?: (?:right now|now|from here|away))?|how far (?:have i got|do i have) to {_PLACE.replace('<to>', '<to2>')}")
_TRAFFIC = _rx(rf"(?:how(?:'s| is)|what(?:'s| is)) the traffic(?: like)?(?: (?:to|on the way to|getting to) {_PLACE})?(?: (?:like|right now|now|this morning|today|looking))*|is there (?:much |any |a lot of |heavy )?traffic(?: (?:to|on the way to) {_PLACE.replace('<to>', '<to2>')})?(?: (?:right now|now|this morning|today))?")
_WHEN_HOME = _rx(r"(?:when|what time|how long (?:until|till|before))(?:'s| is| will| does| do you think)? (?P<who>[a-z][a-z\-]+)(?:'ll| will| is)? (?:be |get |getting |going to be |coming |due |arriving )?(?:back )?home|how far(?: away)?(?:'s| is) (?P<who2>[a-z][a-z\-]+)(?: (?:from home|away|off))?|is (?P<who3>[a-z][a-z\-]+) (?:nearly|almost|close to) home(?: yet)?|how long will (?P<who4>[a-z][a-z\-]+) be")
_NOBODY = frozenset("me us them him her everyone everybody anyone someone people it that this the you siris my a an all your".split())


def _group(m: re.Match[str], stem: str) -> str | None:
    return next((v for k, v in m.groupdict().items() if k.rstrip("0123456789") == stem and v), None)


def _who(m: re.Match[str]) -> str | None:
    who = _group(m, "who")
    return None if _group(m, "mine") or who is None else who


def _has(siris: "SirisAI", name: str) -> bool:
    return siris.tools.get(name) is not None


WHO_ARE_YOU = "I don't know which person in Home Assistant you are. Pick yourself in SirisOS, or set SIRISAI_WHEREABOUTS_PERSON."


def _nobody_picked(siris: "SirisAI") -> Instant | None:
    """Said when "my phone" can't be answered, only where there are people to pick from."""
    from app.household import phones

    if phones.person(siris) is not None or not any(s["entity_id"].startswith("person.") for s in _states(siris)):
        return None
    return Instant([], lambda: WHO_ARE_YOU)


def said(verb: str, rest: str) -> str | None:
    """What to send, in the sender's own words: "ask Sam to get milk" is "Can you get milk?"."""
    verb, rest = verb.lower(), rest.strip(" ,:")
    if verb == "let":
        m = re.match(r"^know(?: that)? (?P<x>.+)$", rest, re.I)
        out = m.group("x") if m else ""
    elif verb == "remind":
        m = re.match(r"^(?:to (?P<do>.+)|(?:that|about) (?P<x>.+))$", rest, re.I)
        out = "" if m is None else f"Don't forget to {m.group('do')}" if m.group("do") else m.group("x")
    elif m := re.match(r"^(?:and ask (?:them|him|her) )?to (?P<not>not )?(?P<do>.+)$", rest, re.I):
        do = re.sub(r"\bme\b", "me", m.group("do"))
        out = f"Please don't {do}" if m.group("not") else f"Can you {do}?"
    elif m := re.match(r"^(?:if|whether) (?P<s>they|he|she) (?P<v>can|could|will|would|want|wants|need|needs) (?P<x>.+)$", rest, re.I):
        v = m.group("v").lower()
        out = f"{'Do you ' + v.rstrip('s') if v.startswith(('want', 'need')) else v.capitalize() + ' you'} {m.group('x')}?"
    elif verb == "ask":
        m = re.match(r"^(?P<w>what|when|where|who|how|why)\b.+$", rest, re.I)
        out = ""   # "ask Sam what time he's home": turning that around is the model's
    else:
        out = re.sub(r"^(?:and (?:say|tell (?:them|him|her))|saying|that says|that|to say)(?: that)? ", "", rest, flags=re.I)
    out = out.strip(" ,:\"'")
    return out[0].upper() + out[1:] if len(out) > 1 else None


def command(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan
    from app.household import phones

    if _has(siris, "phone_ring") and (m := _RING.match(text)):
        who = _who(m)
        if who and who.lower() in _NOBODY or phones.phone(siris, who) is None:
            return None
        return QuickPlan("phone_ring", {"who": who.capitalize()} if who else {}, f"Ringing {who.capitalize() + chr(39) + 's' if who else 'your'} phone.")
    if _has(siris, "phone_message") and (m := _TELL.match(text)):
        who, rest = _group(m, "who") or "", _group(m, "rest") or ""
        if who.lower() in _NOBODY or re.search(r"\b(?:when|every|if (?!they|he|she))\b|^ (?:about|a (?:joke|story)|the (?:weather|time|news))\b", rest, re.I):
            return None   # on a condition, or it's a question for SirisAI
        if re.search(r"\bin \d+ (?:min(?:ute)?|hour)s?$", rest, re.I) and not re.match(r"^ (?:know )?(?:that )?(?:i|we)\b", rest, re.I):
            return None   # "tell Sam dinner's ready in 10 minutes": told then, or told now? "I'll be there in 10" is plain
        message, one = said(m.group("verb") or "text", rest), phones.phone(siris, who)
        if message is None or one is None:
            return None
        return QuickPlan("phone_message", {"who": one.name, "message": message}, f"Sent to {one.name}.")
    return None


# ---- battery ----

def _battery(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import phones

    who = _who(m)
    if not _has(siris, "phone_battery") or who and (who.lower() in _NOBODY or phones.person(siris, who) is None):
        return None
    if who is None and (unknown := _nobody_picked(siris)):
        return unknown

    def say(found: Any) -> str:
        whose = "Your phone" if found["yours"] else f"{found['name']}'s phone"
        if found["percent"] is None:
            return f"{whose} doesn't share its battery with Home Assistant. In its Home Assistant app, turn on the battery sensors under Settings, Companion app, Sensors."
        plugged = "" if found["charging"] is None else " and charging" if found["charging"] and found["percent"] < 100 else ", still plugged in" if found["charging"] else ", and not charging"
        return f"{whose} is at {found['percent']}%{plugged}."

    return Instant([("phone_battery", {"who": who} if who else {})], say)


# ---- getting there ----

def _long(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    hours, rest = divmod(minutes if minutes < 120 else round(minutes / 5) * 5, 60)
    return f"{hours} hour{'' if hours == 1 else 's'}" + (f" and {rest} minutes" if rest else "")


def _far(km: float) -> str:
    return f"{max(100, round(km * 10) * 100)} m" if km < 1 else f"{km:.0f} km" if km >= 10 else f"{km:.1f}".removesuffix(".0") + " km"


def _traffic_said(found: dict[str, Any]) -> str:
    now, usual = found["minutes"], found.get("usual_minutes")
    if not usual:
        return ""
    if now >= usual + max(3, usual * 0.15):
        return f" The traffic's heavier than usual: it's normally {usual}."
    return " The traffic's fine."


_GOING = re.compile(r"\b(?:get to|drive|driving|far|traffic|commute|trip)\b", re.I)
_NOT_A_PLACE = re.compile(r"\b(?:moon|sun|mars|venus|jupiter|saturn|mercury|space|stars?|to|from|and|payday|christmas|weekend)\b", re.I)


def _trip(siris: "SirisAI", to: str, about: str, going: bool = True, asked: str = "") -> Instant | None:
    """`about`: "long", "far" or "traffic"."""
    from app.household import getting_there

    if not _has(siris, "trip_time"):
        return None
    if getting_there.place(_states(siris), to) is None:
        from app.cortex import places as other
        from app.household import places

        if not going and places.plain(to) not in places.known(siris) or _NOT_A_PLACE.search(to) or len(to.split()) > 5:
            return None   # "how long does it take to boil an egg?"
        if whose := re.search(rf"\b(the|my) {re.escape(to)}\b", asked, re.I):
            to = f"{whose.group(1)} {to}"   # "the beach" is one you go to, not a town called Beach
        ok, instead = other._goes(siris, to)  # noqa: SLF001
        if not ok or instead:
            return instead
    if unknown := _nobody_picked(siris):
        return unknown

    def say(found: Any) -> str:
        where = "home" if found["to"] == "home" else found["to"]
        if found["there"]:
            return "You're home already." if where == "home" else f"You're at {where} already."
        if found["km"] is None:
            return "I can't tell where you are: your phone isn't sharing its location with Home Assistant."
        if about == "far":
            return f"You're about {_far(found['km'])} from {where} in a straight line." + (f" Roughly {_long(found['minutes'])} by car." if found["minutes"] and not found["traffic"] else f" It's {_long(found['minutes'])} by car right now." if found["minutes"] else "")
        if found["minutes"] is None:
            return f"{where[0].upper()}{where[1:]} is {_far(found['km'])} away, too far to drive."
        if not found["traffic"]:
            rough = f"Roughly {_long(found['minutes'])} to {where} by car, going by the distance ({_far(found['km'])})."
            if siris.settings.leave_by != "waze":
                return f"{rough} I can't see the traffic: for that, set \"When to leave\" to waze in SirisAI's settings."
            return f"{rough} I can only look up the traffic from a saved place." if found["at"] is None else f"{rough} Waze didn't answer, so I can't say what the traffic's like."
        at = _clock(_now(siris) + timedelta(minutes=found["minutes"]))
        return f"{_long(found['minutes']).capitalize()} to {where}, so you'd be there about {at}.{_traffic_said(found)}"

    return Instant([("trip_time", {"to": to})], say)


def _states(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return clarify.states(siris)


def _how_long(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    return _trip(siris, m.group("to") or "work", "long", bool(_GOING.search(m.group(0))), m.group(0))


def _how_far(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    return _trip(siris, _group(m, "to") or "", "far", True, m.group(0))


def _traffic(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import phones

    to = _group(m, "to")
    if to is None:   # the way you'd be going
        me = phones.person(siris) if _has(siris, "trip_time") else None
        to = "work" if me is not None and me[0].get("state") == "home" else "home"
    return _trip(siris, to, "traffic", True, m.group(0))


def _when_home(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import phones

    who = _group(m, "who") or ""
    if not _has(siris, "trip_time") or who.lower() in _NOBODY or phones.person(siris, who) is None:
        return None

    def say(found: Any) -> str:
        name = found["who"]
        if found["there"]:
            return f"{name} is home already."
        if found["km"] is None:
            return f"I can't tell where {name} is: their phone isn't sharing its location with Home Assistant."
        if found["minutes"] is None:
            raise _Miss
        at = f"at {found['at']}, {_far(found['km'])} from home" if found["at"] else f"about {_far(found['km'])} from home"
        how = "" if found["traffic"] else "roughly "
        return f"{name} is {at}. If they left now it's {how}{_long(found['minutes'])}, so about {_clock(_now(siris) + timedelta(minutes=found['minutes']))}."

    return Instant([("trip_time", {"to": "home", "who": who})], say)


def _cant_ring(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Find my phone" that app/cortex/quick.py couldn't: why not."""
    from app.household import phones

    if not _has(siris, "phone_ring") or _who(m) or phones.phone(siris) is not None:
        return None
    return _nobody_picked(siris) or Instant([], lambda: "I can't reach your phone. It needs the Home Assistant app, signed in as you, with notifications allowed.")


SHAPES = [("can't ring", _RING, _cant_ring), ("phone battery", _BATTERY, _battery), ("phone charging", _CHARGING, _battery), ("when home", _WHEN_HOME, _when_home), ("traffic", _TRAFFIC, _traffic),
          ("how far", _HOW_FAR, _how_far), ("how long to", _HOW_LONG, _how_long)]

__all__ = ["SHAPES", "command", "said"]
