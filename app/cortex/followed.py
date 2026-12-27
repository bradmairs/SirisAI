"""Short words that lean on what was just said (4.95.0).

"How cold did the bedroom get last night?" "And the lounge?" "What's on tomorrow?" "What about Friday?" "Turn on the
kitchen light." "And the lounge lamp." The sentence before is said again with the new part in it, and that has to be one
the rest of SirisAI knows in full; otherwise the message goes to the model, which reads the conversation, as before.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI

STILL = timedelta(minutes=10)
_DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_TIME = rf"(?:today|tonight|tomorrow|yesterday|last night|overnight|this (?:morning|week|weekend|month|year)|last (?:week|weekend|month|year)|in the last week|(?:on |this )?{_DAY})"
_ASKED = re.compile(r"^\W*(?:(?:ok(?:ay)?|so|oh)[, ]+)?(?:and |(?:and )?(?:what|how) about )(?:(?:for|in|on|at|with) )?(?:the |my )?(?P<new>[\w' ]{2,40}?)(?: then| too| as well)?\W*$", re.I)
_TOLD = re.compile(r"^\W*(?:(?:ok(?:ay)?|oh)[, ]+)?(?:(?:and|also) (?:do )?(?:the |my )?(?P<new>[\w' ]{2,40}?)(?: too| as well)?|(?:do )?(?:the |my )(?P<new2>[\w' ]{2,40}?) (?:too|as well)|same (?:for|with) (?:the |my )?(?P<new3>[\w' ]{2,40}?))[ .!]*$", re.I)
_NAMES = ("name", "name2", "name3", "room", "room2", "room3", "who", "city", "city2", "q", "q2", "line", "line2", "t", "t2", "what", "what2", "bought", "bought2")
_COMMAND = re.compile(r"^(?P<verb>(?:turn|switch) (?:on|off)|dim|brighten|open|close|shut|lock|play|pause|mute) (?:the |my )?(?P<name>.+?)$", re.I)
_LEVEL = re.compile(r"^(?P<verb>set|dim|turn) (?:the |my )?(?P<name>.+?) (?P<to>to .+)$", re.I)


def _earlier(siris: "SirisAI", conversation_id: str | None, text: str, now: datetime | None = None) -> list[str]:
    """What was said in the last few minutes, oldest first, without this message."""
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
    return out[-5:]


def question(siris: "SirisAI", conversation_id: str | None, text: str, find: Callable[[str], Any], shapes: list[tuple[str, re.Pattern[str], Any]]) -> str | None:
    """The whole question `text` stands for. `find` says whether one is known."""
    from app.cortex import spoken

    if not _ASKED.match(text):
        return None
    whole: str | None = None
    for said in _earlier(siris, conversation_id, text):
        plain = spoken.tidy(said)
        whole = plain if not _ASKED.match(said) and find(plain) is not None else _with(whole, said, find, shapes) if whole else None
    return _with(whole, text, find, shapes) if whole else None


def _with(whole: str, text: str, find: Callable[[str], Any], shapes: list[tuple[str, re.Pattern[str], Any]]) -> str | None:
    m = _ASKED.match(text)
    if m is None:
        return None
    new = m.group("new").strip()
    tried: list[str] = []
    if re.fullmatch(_TIME, new, re.I):
        tried = [re.sub(rf"\b{_TIME}\b", new, whole, count=1, flags=re.I)] if re.search(rf"\b{_TIME}\b", whole, re.I) else [f"{whole} {new}"]
    else:
        for _, shape, _ in shapes:
            if (was := shape.match(whole)) is None:
                continue
            tried += [f"{whole[:was.start(g)]}{new}{whole[was.end(g):]}" for g in _NAMES if g in was.re.groupindex and was.group(g)]
    return next((t for t in tried if t.lower() != whole.lower() and find(t) is not None), None)


def command(siris: "SirisAI", conversation_id: str | None, text: str) -> str | None:
    """"And the lounge lamp" after "turn on the kitchen light" -> "turn on the lounge lamp"."""
    from app.cortex import spoken

    if text.rstrip().endswith("?") or not (m := _TOLD.match(text)):
        return None
    earlier = [re.sub(r"^(turn|switch) (?!on |off )(.+) (on|off)$", r"\1 \3 \2", spoken.command(s), flags=re.I) if not _TOLD.match(s) else "" for s in _earlier(siris, conversation_id, text)]
    while earlier and not earlier[-1]:   # "and the lamp", "and the fan": all after the same one
        earlier.pop()
    was = (_LEVEL.match(earlier[-1]) or _COMMAND.match(earlier[-1])) if earlier else None
    if was is None or re.search(r"\b(?:when|if|every|at \d|in \d+ (?:min|hour|sec))", earlier[-1], re.I):
        return None
    new = next(g for g in (m.group("new"), m.group("new2"), m.group("new3")) if g).strip()
    if spoken._VERBS.match(new) or spoken._QUESTION.match(new):   # noqa: SLF001 - "and turn off the tv" is whole already
        return None
    return f"{was.group('verb')} the {new}{' ' + was.group('to') if 'to' in was.re.groupindex else ''}"


__all__ = ["command", "question"]
