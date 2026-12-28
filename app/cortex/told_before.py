"""What you've said about something (4.131.0): "what did I say about the fence?", "what have I told you about the
boiler?", "did I mention the holiday house?". From what you asked it to remember, then from your own words in past
conversations, with the day. With nothing found it's the model's, which can look in your longer notes.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from app.core.clock import get_zone
from app.core.user_context import DEFAULT_USER_ID, get_current_user_id
from app.cortex.instant import Instant, _day, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_X = r"(?:(?:the|my|our|a|an) )?(?P<{0}>[\w'’& \-]{{3,50}}?)"
_SAID = _rx(rf"(?:do you remember |can you remember |remind me )?what (?:did i|have i|i) (?:say|said|tell you|told you|mention(?:ed)?)(?: to you)? (?:about|regarding|on) {_X.format('x')}"
            rf"|what(?:'s| is| was| are) my notes? (?:about|on|for) {_X.format('x2')}|(?P<did>did i|have i)(?: ever)? (?:mention(?:ed)?|sa(?:y|id) anything about|t(?:ell|old) you(?: anything)? about) {_X.format('x3')}|(?P<when>when) did i (?:mention|(?:tell you|say anything) about) {_X.format('x4')}")
_WHEN_TOO = re.compile(r"\b(?:yesterday|today|last (?:week|month|year|night)|this (?:week|morning|month)|on \w+day)$", re.I)
_ASKING = re.compile(r"\?\s*$|^\W*(?:(?:and|so|ok(?:ay)?|hey|siris)[, ]+)*(?:what|when|where|who|why|how|which|is|are|am|do|does|did|can|could|will|would|should|has|have|any|show|list|tell me|read|find|search|forget)\b", re.I)


def _own_words(rows: Any, wanted: set[str], conversation: str = "") -> list[dict[str, Any]]:
    """What the person said themselves, once each, the latest first. Not their questions about it."""
    from app.cortex import kept

    out, seen = [], set()
    for r in rows if isinstance(rows, list) else []:
        text = " ".join(str(r.get("text") or "").split())
        if r.get("role") != "user" or _ASKING.search(text) or text.startswith("[") or not wanted <= kept._stems(text) or text.lower() in seen:  # noqa: SLF001
            continue
        if str(r.get("conversation_id") or "").startswith(("self-test", "eval-")):
            continue
        seen.add(text.lower())
        out.append({"text": text, "when": r.get("when")})
    return out


def _on(siris: "SirisAI", when: Any) -> str:
    """"Tue 3 Dec 14:05" -> "on Tuesday", as the tool says it."""
    now = _now(siris)
    try:
        at = datetime.strptime(f"{when} {now.year}", "%a %d %b %H:%M %Y").replace(tzinfo=get_zone(siris.settings.timezone))
    except ValueError:
        return "Before"
    on: date = at.date() if at.date() <= now.date() else at.date().replace(year=now.year - 1)
    said = _day(on, now.date()) if (now.date() - on).days < 7 else f"on {on.day} {on:%B}{f' {on.year}' if on.year != now.year else ''}"
    return said[0].upper() + said[1:]


def _said(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import kept
    from app.cortex.mine import _asks

    about = next((v for k, v in m.groupdict().items() if k.startswith("x") and v), "").strip()
    wanted = kept._stems(about)  # noqa: SLF001
    if not wanted or _WHEN_TOO.search(about) or re.fullmatch(r"(?:it|that|this|them|me|you|anything|something|him|her)", about, re.I):
        return None
    known = kept._fits(kept._every(siris), wanted) if _asks(siris, "recall") else []  # noqa: SLF001
    word = max(wanted, key=len)

    def say(_told: Any, rows: Any) -> str | None:
        own = [r for r in _own_words(rows, wanted) if not any(kept._stems(str(k["content"])) <= kept._stems(r["text"]) for k in known)]  # noqa: SLF001
        parts = [f"You told me: {'. '.join(kept._said(k) for k in known[:3])}."] if known else []  # noqa: SLF001
        me = "you said" if get_current_user_id() == DEFAULT_USER_ID else "this was said"   # conversations don't say whose they were
        short = [f"{_on(siris, r['when'])} {me}: \"{r['text'][:160].rstrip(' .')}{'...' if len(r['text']) > 160 else ''}\"." for r in own[:1 if known else 2]]
        if m.group("when") and own:
            return short[0]
        if not parts and not short:
            return "Not that I can find." if m.group("did") else None
        return f"{'Yes. ' if m.group('did') else ''}{' '.join([*parts, *short])}"

    return Instant([("recall", {"query": about}), ("search_conversations", {"query": word, "limit": 30})], say, optional=True)


SHAPES = [("said about", _SAID, _said)]
