"""Jarvis in the replies that don't come from the model (NEXT_VERSION).

Most everyday requests are answered with fixed wording now, which is quick and right but read like a form: "Done, the
Lounge Lamp is off." The personality (app/cortex/persona.py) only ever reached the model. `put` gives such a reply its
manner: a butler's "Very good, sir", a sir where one belongs, "I'm afraid" for bad news, and now and then a dry remark.

It's plain text work, with no model and nothing looked up. The facts are left word for word: names, numbers, times and
quoted text are never touched, a remark is never made over bad news, and there's one "sir" to a reply. "Call me Brad"
in the extra personality instructions is who it says instead, and the plain style leaves everything alone.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.config import Settings

_NOT_SIR = re.compile(r"\b(?:don't|do not|never|stop|no)\b[^.]{0,30}\bsir\b", re.I)
_CALL_ME = re.compile(r"\b(?:call|address) me (?:as )?[\"']?(?P<n>(?!sir\b|when|if|on|back|at|by|in|the\b)[A-Za-z][\w'-]{1,20})", re.I)
_EVERY = 4   # replies between remarks, at least

_DONE = ("Done, sir.", "Very good, sir.", "Certainly, sir.", "As you wish, sir.")
_WILL = ("Very good, sir.", "Of course, sir.", "Certainly, sir.")
_WHOLE = {   # replies that are nothing but manners
    "okay.": ("Very good, sir.", "As you wish, sir."), "done.": ("Done, sir.",), "you're welcome.": ("My pleasure, sir.", "Always a pleasure, sir.", "At your service, sir."),
    "good.": ("Glad to hear it, sir.", "Splendid, sir."), "okay, i won't.": ("As you wish, sir. I won't.",), "okay, i'll leave them.": ("As you wish, sir. I'll leave them be.",),
    "okay, i've left them alone.": ("Very good, sir. I've left them alone.",),
}
# Now and then, after a reply that's nothing but good news.
_REMARKS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (re.compile(r"^Done, all the lights are off\.$"), ("Do mind the furniture.", "Darkness suits the place.")),
    (re.compile(r"^Undone: [^.]+\.$"), ("We'll say no more about it.", "As though it never happened.")),
    (re.compile(r"^Playing [^.]+\.$"), ("An excellent choice.", "I do approve.")),
    (re.compile(r"^Okay, [\w ]+, until [\d:]+ [ap]m\.$"), ("I shall watch the clock so you needn't.", "I'll be counting.")),
    (re.compile(r"^Everything's fine: [^.]+\.$"), ("I take no credit, naturally.", "I'm almost disappointed.")),
    (re.compile(r"^-?[\d.,$%]+ (?:plus|minus|times|divided by|of) [\d.,$%]+ is [\d.,$-]+\.$"), ("I did check my working.", "A pleasure to be asked an easy one.")),
    (re.compile(r"^Yes, probably: \d+% chance [^.]+\.$"), ("An umbrella would be prudent.",)),
    (re.compile(r"^Nothing(?: else)? (?:on|in your calendar)[^.]*\.$"), ("A rare luxury.", "I shan't tell a soul.")),
    (re.compile(r"^Okay, cancelled: [^.]*[Tt]imer\.$"), ("Time can wait, it seems.",)),
)
_BAD = re.compile(r"\b(?:couldn't|can't|cannot|won't work|didn't|isn't|aren't|wasn't|failed|except|instead|not \d|unavailable|wrong|sorry)\b", re.I)
_AFRAID = re.compile(r"^(?:I (?:couldn't|can't|can only|don't (?:know|have))\b|That didn't work\b|Nothing's? (?:found|came up)\b|The [^.]{2,60}? (?:is|are) at \d+%, not \d+%)")
_GREETING = re.compile(r"^(?P<g>Good (?:night|morning|afternoon|evening)|Hello|Hi|Hey|Welcome (?:home|back)|Goodbye|Bye|Happy birthday)(?P<p>[.,!])")
_ASKS = re.compile(r"^(?:Did|Do|Does|Shall|Should|Which|What|Are|Is|Would|Want|Can|Could|How|Who|Where|When|Have|Has|For|At)\b")
_HEADING = re.compile(r"^(?!(?:Music|Plex|Fine|Also|Reminders?)\b)(?P<h>[A-Z\d][\w' ]{1,34}): (?=\S)")
_FIRST = re.compile(r"^(?P<s>[^\".!?\n:]{6,140}(?:[a-z\d]{2}|%|°C|[a-z\d]\)))(?<! St)(?<! Rd)(?<! Dr)(?<! Mr)(?<! Ms)(?<! No)(?<! vs)(?P<p>[.!]) (?=[A-Z\"])")
_LIKE_A_NAME = re.compile(r"^(?:I|I'[a-z]+|[A-Z][a-z]*[A-Z]\w*)\b")

_lock = threading.Lock()
_turns: dict[str, int] = {}
_since = _EVERY
_said: "OrderedDict[str, str]" = OrderedDict()   # what was said -> the plain words, for the parts that read them back


def on(settings: "Settings | None") -> bool:
    return (getattr(settings, "persona_style", "") or "").strip().lower() == "jarvis"


def _someone_else(settings: "Settings") -> bool:
    """A child, a guest, or a voice that's known and isn't the owner's: they never asked to be "sir"."""
    from app.core import identity
    from app.core.user_context import DEFAULT_USER_ID, get_current_user_id, get_turn_role

    who, owners = get_current_user_id(), [o.lower() for o in identity.owners(settings)]
    return get_turn_role() in ("child", "guest") or bool(owners and who != DEFAULT_USER_ID and who.lower() not in owners)


def called(settings: "Settings") -> str:
    """What to call them: "sir", the name they asked for, or "" for nothing."""
    own = settings.persona or ""
    if _someone_else(settings):
        return ""
    if m := _CALL_ME.search(own):
        return m.group("n")
    return "" if _NOT_SIR.search(own) else "sir"


def to_them(settings: "Settings", line: str) -> str:
    """A line written with "sir" in it, for whoever it is."""
    who = called(settings)
    if who == "sir":
        return line
    return re.sub(r"\bsir\b", who, line) if who else re.sub(r",? sir\b", "", line)


def _next(kind: str, lines: tuple[str, ...]) -> str:
    """In turn, so the same words don't come twice running."""
    n = _turns.get(kind, -1) + 1
    _turns[kind] = n
    return lines[n % len(lines)]


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _small(text: str) -> str:
    """"The Lounge Lamp is..." after "I'm afraid"."""
    return text if _LIKE_A_NAME.match(text) else re.sub(r"^(?:The|That|Nothing|There|It)\b", lambda m: m.group().lower(), text)


def _with_sir(text: str) -> str:
    """`text` with one "sir" where a person would put it, or as it was when there's no good place."""
    if re.search(r"\bsir\b", text, re.I) or "\n" in text:
        return text
    if m := _GREETING.match(text):
        return f"{m.group('g')}, sir{text[m.start('p'):]}"
    if m := re.match(r"^(Yes|No), ", text):
        return f"{m.group(1)}, sir, {text[m.end():]}"
    if m := re.match(r"^(Yes|No)(?=[.:])", text):
        return f"{m.group(1)}, sir{text[m.end():]}"
    if text.endswith("?") and text.count("?") == 1 and "\"" not in text[-12:] and _ASKS.match(text):   # not an email's subject
        return f"{text[:-1]}, sir?"
    if m := _HEADING.match(text):
        return f"{m.group('h')}, sir: {text[m.end():]}"
    if m := _FIRST.match(text):
        return f"{m.group('s')}, sir{text[m.start('p'):]}"
    if text.endswith((".", "!")) and len(text) <= 130 and not text.endswith(".."):
        return f"{text[:-1]}, sir{text[-1]}"
    return text


def _manner(text: str) -> str:
    if (whole := _WHOLE.get(text.lower())) is not None:
        return _next(text.lower(), whole)
    if m := re.match(r"^Done, (?=except\b)", text):
        return f"Done, sir, {text[m.end():]}"
    if m := re.match(r"^Done[,.] ", text):
        return f"{_next('done', _DONE)} {_capital(text[m.end():])}"
    if m := re.match(r"^Okay[,.] ", text):
        return f"{_next('will', _WILL)} {_capital(text[m.end():])}"
    if m := re.match(r"^Got it(?P<c>[:,.]) ", text):
        return f"Noted, sir{':' if m.group('c') == ':' else '.'} {text[m.end():] if m.group('c') == ':' else _capital(text[m.end():])}"
    if m := re.match(r"^Undone: ", text):
        return f"Consider it undone, sir: {text[m.end():]}"
    if m := re.match(r"^Sorry\. ", text):
        return f"{_next('sorry', ('My mistake, sir.', 'My apologies, sir.'))} {text[m.end():]}"
    if _AFRAID.match(text):
        return _with_sir(f"I'm afraid {_small(text)}")
    return _with_sir(text)


def _remark(text: str) -> str:
    global _since
    _since += 1
    if _since < _EVERY or _BAD.search(text):
        return ""
    for shape, lines in _REMARKS:
        if shape.match(text):
            _since = 0
            return f" {_next(shape.pattern, lines)}"
    return ""


def put(settings: "Settings | None", text: str) -> str:
    """A reply worded without the model, in the personality that's chosen. Never raises, and never in the way."""
    if not text or settings is None or not on(settings):
        return text
    try:
        with _lock:
            if text in _said:   # "say that again"
                return text
            out = to_them(settings, _manner(text)) + _remark(text)
            if out != text:
                _said[out] = text
                while len(_said) > 400:
                    _said.popitem(last=False)
        return out
    except Exception:  # noqa: BLE001 - the plain answer is still the answer
        return text


_ALOUD = ("Pardon the interruption, sir.", "If I may, sir.", "A moment of your time, sir.")


def aloud(settings: "Settings", message: str, title: str | None = None) -> str:
    """A notification read out while you're home: it isn't an answer, so he announces himself first."""
    said = f"{title}. {message}" if title and not title.startswith("SirisAI") else message
    if not on(settings) or re.search(r"\bsir\b", said, re.I):
        return said
    with _lock:
        return f"{to_them(settings, _next('aloud', _ALOUD))} {said}"


def plain(text: str) -> str:
    """The plain words of something `put` said, for the parts of SirisAI that read an answer back; else `text`."""
    return _said.get(text, text)


__all__ = ["aloud", "called", "on", "plain", "put", "to_them"]
