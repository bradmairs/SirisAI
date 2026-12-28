"""Short words that lean on what was just said (4.95.0).

"How cold did the bedroom get last night?" "And the lounge?" "What's on tomorrow?" "What about Friday?" "Turn on the
kitchen light." "And the lounge lamp." The sentence before is said again with the new part in it, and that has to be one
the rest of SirisAI knows in full; otherwise the message goes to the model, which reads the conversation, as before.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STILL = timedelta(minutes=10)
_DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_TIME = rf"(?:today|tonight|tomorrow|yesterday|last night|overnight|this (?:morning|week|weekend|month|year)|last (?:week|weekend|month|year)|next (?:week|weekend|month)|(?:on )?the weekend|in the last week|(?:on |this )?{_DAY})"
_ASKED = re.compile(r"^\W*(?:(?:ok(?:ay)?|so|oh)[, ]+)?(?:and (?!(?:what|how) about )|(?:and )?(?:what|how) about )(?:(?:for|in|on|at|with) )?(?:the |my )?(?P<new>[\w' ]{2,40}?)(?: then| too| as well)?\W*$", re.I)
_TOLD = re.compile(r"^\W*(?:(?:ok(?:ay)?|oh)[, ]+)?(?:(?:and|also) (?:do )?(?:the |my )?(?P<new>[\w' ]{2,40}?)(?: too| as well)?|(?:do )?(?:the |my )(?P<new2>[\w' ]{2,40}?) (?:too|as well)|same (?:for|with) (?:the |my )?(?P<new3>[\w' ]{2,40}?))[ .!]*$", re.I)
_NAMES = ("name", "name2", "name3", "room", "room2", "room3", "who", "city", "city2", "q", "q2", "line", "line2", "t", "t2", "what", "what2", "bought", "bought2", "to", "to2", "place")
_COMMAND = re.compile(r"^(?P<verb>(?:turn|switch) (?:on|off)|dim|brighten|open|close|shut|lock|play|pause|mute|restart) (?:the |my )?(?P<name>.+?)$", re.I)
_LEVEL = re.compile(r"^(?P<verb>set|dim|turn) (?:the |my )?(?P<name>.+?) (?P<to>to .+)$", re.I)

_MADE = re.compile(r"^(?P<verb>make) (?:the |my )?(?P<name>.+?) (?P<to>(?:a (?:little |tiny )?(?:bit|little|lot|touch) )?(?:brighter|dimmer|darker|warm white|cool white|white|red|orange|yellow|green|blue|purple|pink))$", re.I)


_KIND_WORDS = re.compile(r"^(?:(?:that's |thats |ok(?:ay)? |oh )*(?:perfect|great|nice|good|lovely|awesome|excellent|brilliant|cool|beautiful|better|much better|ok(?:ay)?|thanks?|thank you|cheers|ta)(?: (?:one|job|siris|mate|thanks|thank you|a lot|so much))*)$", re.I)


def earlier(siris: "SirisAI", conversation_id: str | None, text: str, now: datetime | None = None, in_full: bool = True) -> list[str]:
    """What was said in the last few minutes, oldest first, without this message or the "thanks" between; and, unless
    `in_full` is False, as the whole request each came to (4.119.0, app/cortex/carry_on.py)."""
    from app.cortex import carry_on

    if not conversation_id:
        return []
    now = now or datetime.now(UTC)
    out = []
    for m in siris.conversation.get_messages(conversation_id)[-16:]:
        at = datetime.fromisoformat(m["created_at"])
        if m["role"] == "user" and now - (at if at.tzinfo else at.replace(tzinfo=UTC)) <= STILL:
            out.append(" ".join(str(m.get("content") or "").split()))
    if out and out[-1] == " ".join(text.split()):
        out.pop()
    out = [o for o in out if not _KIND_WORDS.match(o.strip(" .!"))]
    return [carry_on.in_full(siris, conversation_id, o) if in_full else o for o in out[-5:]]


def question(siris: "SirisAI", conversation_id: str | None, text: str, find: Callable[[str], Any], shapes: list[tuple[str, re.Pattern[str], Any]]) -> str | None:
    """The whole question `text` stands for. `find` says whether one is known."""
    from app.cortex import spoken

    if not _ASKED.match(text) or re.match(r"^\W*and (?:another|one more)\b", text, re.I):
        return None
    whole: str | None = None
    today = clock.now_local(siris.settings.timezone).date()
    for said in earlier(siris, conversation_id, text):
        plain = spoken.tidy(said)
        whole = plain if not _ASKED.match(said) and find(plain) is not None else _with(whole, said, find, shapes, today) if whole else None
    return _with(whole, text, find, shapes, today) if whole else None


def _with(whole: str, text: str, find: Callable[[str], Any], shapes: list[tuple[str, re.Pattern[str], Any]], today: date | None = None) -> str | None:
    from app.cortex import carry_on

    m = _ASKED.match(text)
    if m is None:
        return None
    new = m.group("new").strip()
    tried: list[str] = []
    if re.fullmatch(r"weekend", new, re.I):   # 4.119.0
        new = "this weekend"
    if re.fullmatch(r"(?:the )?(?:day after(?: (?:that|tomorrow))?|next day|following day)", new, re.I):
        new = carry_on.next_day("tomorrow" if new.lower().endswith("tomorrow") else whole, today or date.today()) or new
    if re.fullmatch(_TIME, new, re.I):
        day = f"on {new}" if re.fullmatch(_DAY, new, re.I) else new
        tried = [re.sub(rf"\b{_TIME}\b", n, whole, count=1, flags=re.I) for n in dict.fromkeys((new, day))] if re.search(rf"\b{_TIME}\b", whole, re.I) else [f"{whole} {new}", f"{whole} {day}"]
        if re.search(r"\bmy (?:day|week)\b|^how (?:was|did|is|am) ", whole, re.I):
            tried.append(f"how was {new}")   # 4.119.0: "how was my day?" "And yesterday?"
    else:
        if one := re.fullmatch(r"(?P<w>.+?) (?P<s>ones?)", new, re.I):   # 4.131.0: "is the kitchen light on?" "What about the office one?"
            for _, shape, _ in shapes:
                if (was := shape.match(whole)) is not None:
                    tried += [f"{whole[:was.start(g)]}{one.group('w')} {had[-1]}{whole[was.end(g):]}" for g in _NAMES if g in was.re.groupindex and was.group(g) and len(had := was.group(g).split()) > 1]
        for _, shape, _ in shapes:
            if (was := shape.match(whole)) is None:
                continue
            tried += [f"{whole[:was.start(g)]}{new}{whole[was.end(g):]}" for g in _NAMES if g in was.re.groupindex and was.group(g)]
        if top := re.match(rf"^what(?:'s| is) my biggest expense(?P<t> {_TIME})?$", whole, re.I):   # 4.121.0: "on what?" "And groceries?"
            tried.append(f"how much have i spent on {new}{top.group('t') or ''}")
        if re.search(r"\bspen[dt]\b", whole, re.I) and not re.search(r"\b(?:on|at) ", whole, re.I):   # 4.119.0
            tried += [f"{whole} on {new}", re.sub(rf"\b({_TIME})$", rf"on {new} \1", whole, flags=re.I)]
        if (side := re.fullmatch(r"(inside|outside|upstairs|downstairs)", new, re.I)) and re.search(r"\b(?:in|out|up|down)(?:side|stairs)\b", whole, re.I):
            tried.append(re.sub(r"\b(?:in|out|up|down)(?:side|stairs)\b", side.group(1).lower(), whole, count=1, flags=re.I))
        if re.search(r"\b(?:hot|cold|warm|cool|temperature)\b", whole, re.I):   # "is it hot outside?" "What about inside?" "And in the office?"
            tried.append("what's the temperature inside" if new.lower() == "inside" else f"what's the temperature in the {new}")
        if re.search(r"\b(?:weather|rain|forecast|hot|cold|warm|windy|umbrella)\b", whole, re.I):
            other = re.sub(rf" in (?!the\b)[\w' ]+?(?=$| {_TIME}$)", "", whole, flags=re.I)   # 4.131.0: "and in Ballarat?" after Geelong
            at_end = re.search(rf"\b{_TIME}$", other, re.I)
            tried += [re.sub(rf"\b({_TIME})$", rf"in {new} \1", other, flags=re.I)] if at_end else [f"{other} in {new}"]
        from app.cortex import compare

        tried += compare.instead(whole, new)   # NEXT_VERSION: "compare my sleep this week with last week" "And my steps?"
    return next((t for t in tried if t.lower() != whole.lower() and find(t) is not None), None)


def command(siris: "SirisAI", conversation_id: str | None, text: str) -> str | None:
    """"And the lounge lamp" after "turn on the kitchen light" -> "turn on the lounge lamp"."""
    from app.cortex import spoken

    if text.rstrip().endswith("?") or not (m := _TOLD.match(text)):
        return None
    before = [re.sub(r"^(turn|switch) (?!on |off )(.+) (on|off)$", r"\1 \3 \2", spoken.command(s), flags=re.I) if not _TOLD.match(s) else "" for s in earlier(siris, conversation_id, text)]
    while before and not before[-1]:   # "and the lamp", "and the fan": all after the same one
        before.pop()
    new_ = next(g for g in (m.group("new"), m.group("new2"), m.group("new3")) if g).strip().lower()
    if before and new_ in ("upstairs", "downstairs") and re.search(r"\b(?:up|down)stairs\b", before[-1], re.I):   # 4.119.0
        return re.sub(r"\b(?:up|down)stairs\b", new_, before[-1], flags=re.I)
    was = (_LEVEL.match(before[-1]) or _MADE.match(before[-1]) or _COMMAND.match(before[-1])) if before else None
    if was is None or re.search(r"\b(?:when|if|every|at \d|in \d+ (?:min|hour|sec))", before[-1], re.I):
        return None
    new = next(g for g in (m.group("new"), m.group("new2"), m.group("new3")) if g).strip()
    if spoken._VERBS.match(new) or spoken._QUESTION.match(new):   # noqa: SLF001 - "and turn off the tv" is whole already
        return None
    return f"{was.group('verb')} the {new}{' ' + was.group('to') if 'to' in was.re.groupindex else ''}"


__all__ = ["command", "earlier", "question"]
