"""The way people say things, made plain (4.87.0).

app/cortex/quick.py, later.py and instant.py know one or two wordings of each command. People say "can you turn the
kitchen light off for me", "kitchen light off", "turn the lights off in the lounge", "turn it back on", and speech comes
with its numbers as words. Each of those went to the model, which is slower and sometimes picks the wrong thing. Here
the politeness is taken off and the sentence is put in the one order the rest knows.

Nothing is decided here: what comes out still has to be a whole command about something that's really in the house, or
the message goes to the model, in its own words, as before.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STILL_IT = timedelta(minutes=10)

_LEAD = re.compile(r"^\W*(?:please|(?:ok(?:ay)?|hey|hi)(?: siris(?:ai)?)?|siris(?:ai)?|so|and|then|oh|now|actually|alright|um+|uh+|(?:can|could|would|will) you(?: please| just| quickly)*|"
                   r"(?:i want|i'd like|i need) you to|just|go ahead and)\b[, ]+(?=\S)", re.I)
_TAIL = re.compile(r"(?:[, ]+(?:please|thanks(?: mate)?|thank you|cheers|mate|siris|for me|(?:right )?now|(?:can|could|would|will) you))$", re.I)
_ONES = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
_TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SAID = rf"(?:(?:{'|'.join(_TENS)})(?:[ -](?:{'|'.join(_ONES)}))?|{'|'.join(_TEENS)}|{'|'.join(_ONES)}|(?:a |one )?hundred)"
_UNITS = r"(?:%|percent|per cent|degrees?|seconds?|secs?|minutes?|mins?|hours?|hrs?)\b"
_NUMBER = re.compile(rf"\b{_SAID}(?=[ -]{_UNITS})|(?<=\bto ){_SAID}$|(?<=\bat ){_SAID}$", re.I)

_QUESTION = re.compile(r"^(?:is|are|was|were|do|does|did|has|have|what|what's|which|who|who's|when|when's|where|where's|why|how|how's|if|i|i'm|i'll|it's|we|should)\b", re.I)
# "The lights are off" says how things are; it doesn't ask for anything.
_STATEMENT = re.compile(r"\b(?:is|are|was|were|be|been|isn't|aren't|not|never|still|stay|stays|stayed|went|goes|go|came|come|keeps?|too|already|just|have|has|had|should|if|because)\b|"
                        r"\w's\b", re.I)
_VERBS = re.compile(r"^(?:turn|switch|put|flick|dim|brighten|set|make|bring|change|open|close|shut|lock|unlock|play|pause|resume|stop|mute|unmute|skip|next|previous|"
                    r"run|activate|start|cancel|undo|add|remind|tell|show|give|find|get|call|text|send|leave|keep|lights|all)\b", re.I)
_KINDS = r"(?:lights?|lamps?|fans?|heater|heating|tv|telly|speakers?|music|blinds?|curtains?)"
_ROOM_LAST = re.compile(rf"^(?P<verb>turn|switch|put) (?P<state>on|off) (?:the )?(?P<kind>{_KINDS}) (?:in|on) (?:the |my )?(?P<room>[\w' ]+?)$", re.I)


_SHORT = {"im": "i'm", "ive": "i've", "ill": "i'll", "whats": "what's", "wheres": "where's", "whos": "who's", "hows": "how's", "whens": "when's", "its": "it's", "thats": "that's",
          "dont": "don't", "cant": "can't", "didnt": "didn't", "isnt": "isn't", "youre": "you're", "theres": "there's", "were": "we're"}
_NO_MARK = re.compile(r"\b(?:im|ive|whats|wheres|whos|hows|whens|thats|dont|cant|didnt|isnt|youre|theres)\b|^its(?= (?:too|really|so|very|a|cold|hot|dark|bright|freezing|getting|pretty|stuffy)\b)|"
                      r"^were(?= (?:out|home|back|heading|going|leaving|low|running|nearly|almost|all)\b)|^ill(?= be\b)", re.I)


def apostrophes(text: str) -> str:
    """"whats on" -> "what's on": typed in a hurry, it was a different question."""
    return _NO_MARK.sub(lambda m: _SHORT[m.group(0).lower()], text)


def number(text: str) -> int | None:
    """"twenty one" -> 21."""
    total = 0
    for w in re.split(r"[ -]", text.lower().strip()):
        if w in ("a", "one") and "hundred" in text.lower():
            continue
        if w == "hundred":
            return 100
        value = {**_ONES, **_TEENS, **_TENS}.get(w)
        if value is None:
            return None
        total += value
    return total or None


def tidy(text: str) -> str:
    """Without the politeness, and with its numbers as numbers."""
    text = apostrophes(" ".join((text or "").replace("\u2019", "'").split()).rstrip(" .!?,"))
    before = None
    while before != text:
        before = text
        text = _TAIL.sub("", _LEAD.sub("", text)).rstrip(" .!?,")
    text = _NUMBER.sub(lambda m: str(number(m.group(0)) or m.group(0)), text)
    return re.sub(r"\bper cent\b", "percent", text)


def command(text: str) -> str:
    """A home command in the order the shapes in quick.py know: "kitchen light off" -> "turn off the kitchen light"."""
    text = tidy(text)
    text = re.sub(r"^(?:kill|power off|flick off|shut off) (?=\S)", "turn off ", text, flags=re.I)
    text = re.sub(r"^(?:power on|flick on) (?=\S)", "turn on ", text, flags=re.I)
    text = re.sub(r"^flick (?=\S)", "turn ", text, flags=re.I)
    text = re.sub(rf"^(?:i (?:need|want|'d like)|i'd like|(?:can|could) (?:i|we) have) (?:the |my )(?P<n>[\w' ]+?) (?P<s>on|off)$", r"turn \g<s> the \g<n>", text, flags=re.I)
    text = re.sub(r"^(?:make sure|ensure|check that) (?:that )?(?:the |my )(?P<n>[\w' ]+?) (?:is|are) (?:turned |switched )?(?P<s>on|off)$", r"turn \g<s> the \g<n>", text, flags=re.I)
    text = re.sub(r"^(?:the |my )(?P<n>[\w' ]+?) (?:should|needs? to|has to|have to) be (?:turned |switched )?(?P<s>on|off)$", r"turn \g<s> the \g<n>", text, flags=re.I)
    text = re.sub(r"\btelly\b", "tv", text, flags=re.I)
    text = re.sub(r" back (on|off)\b", r" \1", text, flags=re.I)
    text = re.sub(r" to (?:full|max|maximum)(?: brightness)?$", " to 100%", text, flags=re.I)
    text = re.sub(r" to half(?: brightness)?$", " to 50%", text, flags=re.I)
    if not _VERBS.match(text) and not _QUESTION.match(text) and not _STATEMENT.search(text) and len(text.split()) <= 7:
        if m := re.match(r"^(?:the )?(?P<name>.+?) (?P<state>on|off)(?P<room> in (?:the |my )?[\w' ]+)?$", text, re.I):
            text = f"turn {m.group('state')} the {m.group('name')}{m.group('room') or ''}"
        elif m := re.match(r"^(?:the )?(?P<name>.+?) (?P<to>(?:to|at) \d{1,3} ?(?:%|percent))$", text, re.I):
            text = f"set the {m.group('name')} {m.group('to')}"
    # "turn the lights off in the kitchen", "turn off the lights in the kitchen" -> "turn off the kitchen lights"
    text = re.sub(rf"^(turn|switch|put) (?:the )?((?:all (?:of )?the )?{_KINDS}) (on|off) (?=in )", r"\1 \3 the \2 ", text, flags=re.I)
    text = re.sub(r"^((?:turn|switch|put) (?:on|off)) (?:the )?all (?:of )?(?:the )?(?=lights in |[\w' ]+ lights$)", r"\1 the ", text, flags=re.I)
    text = re.sub(r"^(turn|switch|put) all (?:of )?(?:the )?([\w' ]+ lights) (on|off)$", r"\1 \3 the \2", text, flags=re.I)
    if (m := _ROOM_LAST.match(text)) and not re.search(r"\b(?:and|at|for|in)\b", m.group("room")):
        text = f"{m.group('verb')} {m.group('state')} the {m.group('room')} {m.group('kind')}"
    return text


# ---- "it" ----

_IT = re.compile(r"^(?P<verb>turn|switch|put|dim|brighten|make|set|open|close|shut|lock|unlock|pause|play|resume|mute|unmute)(?P<state> (?:on|off|up|down))? "
                 r"(?P<it>it|that one|that|this|them|those|these)\b(?! (?:one|light|lamp|fan|room)\b)(?!.*\b(?:warmer|hotter|cooler|colder|louder|quieter)\b)(?P<rest>.*)$", re.I)


def _entities(arguments: dict[str, Any]) -> list[str]:
    inner = arguments.get("arguments")
    if isinstance(inner, dict):   # do_later: what it will do
        return _entities(inner)
    found = arguments.get("entity_id") or arguments.get("player")
    if isinstance(found, str) and found.startswith("["):
        try:
            found = json.loads(found)
        except ValueError:
            return []
    return [e for e in (found if isinstance(found, list) else [found]) if isinstance(e, str) and "." in e]


def last_things(siris: "SirisAI", conversation_id: str | None, now: datetime | None = None) -> list[str]:
    """What the last thing done or asked about in this conversation was to: the entities, or [] when there's nothing recent."""
    if not conversation_id:
        return []
    now = now or datetime.now(UTC)
    found: list[str] = []
    for m in reversed(siris.conversation.get_messages(conversation_id)[-14:]):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > STILL_IT:
            break
        if m["role"] == "user" and found:
            break
        if m["role"] == "tool" and str(m.get("tool_name") or "").startswith(("home_assistant_", "home_history", "do_later")):
            found = [e for e in _entities(m.get("tool_arguments") or {}) if e not in found] + found
        elif m["role"] == "tool" and m.get("tool_name") in ("music_play", "music_move"):   # NEXT_VERSION: "play some jazz in the kitchen", "turn it up"
            try:
                found = [e for e in _entities(json.loads(m.get("content") or "{}")) if e not in found] + found
            except (ValueError, AttributeError):
                pass
    return found


_MORE = re.compile(r"^(?:make (?:it|that|this) )?(?P<bit>(?:a (?:little )?bit|a little|slightly|much|a lot) )?(?P<way>brighter|dimmer|darker|warmer|cooler)$", re.I)
_IS_IT = re.compile(r"^(?:is|are) (?:it|that|they) (?:still )?(?P<state>on|off|open|closed|shut|locked|unlocked)$", re.I)


def _just_one(siris: "SirisAI", conversation_id: str | None) -> dict[str, Any] | None:
    from app.cortex import clarify

    ids = last_things(siris, conversation_id)
    return next((s for s in clarify.states(siris) if s["entity_id"] == ids[0]), None) if len(ids) == 1 else None


def asked_of_it(siris: "SirisAI", conversation_id: str | None, text: str) -> str:
    """"Is it on?" -> "is the Kitchen Light on", as `with_it` does for a command."""
    from app.cortex import clarify

    m = _IS_IT.match(text)
    one = _just_one(siris, conversation_id) if m else None
    return f"is the {clarify.label(one)} {m.group('state')}" if m and one else text


def with_it(siris: "SirisAI", conversation_id: str | None, text: str) -> str:
    """"turn it back on" -> "turn the Kitchen Light on", when it's plain what "it" is; else `text` untouched."""
    from app.cortex import clarify

    if more := _MORE.match(text):   # "a bit brighter", and "warmer" about a light just talked about, not the heating
        one = _just_one(siris, conversation_id)
        return f"make the {clarify.label(one)} {more.group('bit') or ''}{more.group('way')}" if one and one["entity_id"].startswith("light.") else text
    m = _IT.match(text)
    if m is None:
        return text
    ids = last_things(siris, conversation_id)
    many = m.group("it").lower() in ("them", "those", "these")
    if not ids or (len(ids) > 1 and not many) or len(ids) > 6:
        return text
    names = {s["entity_id"]: clarify.label(s) for s in clarify.states(siris)}
    said = [names[i] for i in ids if i in names]
    if len(said) != len(ids) or len({n.lower() for n in said}) != len(said):
        return text
    if m.group("verb").lower() in ("put", "make") and not re.fullmatch(r"(?: back)? (?:on|off)|(?: a bit| a little| much| a lot)? (?:brighter|dimmer|darker)", (m.group("state") or "") + m.group("rest"), re.I) \
            and not (m.group("verb").lower() == "make" and re.fullmatch(r" [a-z]+(?: white)?", m.group("rest"), re.I)):
        return text   # "put that on the shopping list"
    verb, state, rest = m.group("verb"), (m.group("state") or ""), re.sub(r"^ back(?= (?:on|off)$)", "", m.group("rest"), flags=re.I)
    if len(said) > 1:
        state = state or (f" {rest.strip()}" if rest.strip().lower() in ("on", "off") else "")
        if verb.lower() not in ("turn", "switch", "put") or state.strip().lower() not in ("on", "off") or (rest.strip() and rest.strip().lower() != state.strip().lower()):
            return text
        return f"{verb}{state} the {', the '.join(said[:-1])} and the {said[-1]}"
    return f"{verb}{state} the {said[0]}{rest}"


def unclear(text: str) -> bool:
    return bool(_IT.match(text)) and not re.match(r"^(?:pause|play|resume|mute|unmute)\b", text, re.I)


__all__ = ["asked_of_it", "command", "last_things", "number", "tidy", "unclear", "with_it"]
