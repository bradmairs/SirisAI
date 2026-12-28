"""Did it work? (4.107.0)

"Did that work?" after a command looks at the device itself, rather than at what was said about it. "Which devices keep
missing commands?" and "how reliable is the lounge lamp?" are answered from the count kept of every home command
(app/household/missed.py), and "what isn't responding?" from Home Assistant as it is now.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _Miss, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_DID_IT = _rx(r"(?:did|has|have) (?:it|that|they) (?:actually |really )?(?:work(?:ed)?|go through|gone through|happen(?:ed)?|take|taken|(?:turn(?:ed)?|go|gone|come|switch(?:ed)?) (?:on|off))(?: yet| okay| ok| this time| now)?")
STILL = timedelta(minutes=15)
_THINGS = r"(?:devices?|lights?|lamps?|plugs?|switch(?:es)?|things?|bulbs?)"
_MISSING = _rx(rf"(?:which|what) (?:of (?:the|my) )?{_THINGS} (?:keeps? (?:on )?(?:missing(?: commands)?|failing|dropping out|not (?:working|responding))|(?:is|are)(?:n't| not) (?:very )?reliable|(?:is|are|has been|have been) (?:the )?(?:least reliable|(?:most )?unreliable|playing up)|(?:don't|doesn't|do not) (?:always )?(?:do as (?:they're|it's) (?:told|asked)|work properly|listen))"
               rf"|what(?:'s| is| has been|'s been) (?:unreliable|playing up)|(?:is|are) (?:anything|any {_THINGS}) (?:unreliable|playing up)|how reliable are (?:my|the) {_THINGS}")
_HOW_RELIABLE = _rx(r"(?:how reliable is|is) (?:the |my )?(?P<name>[\w' \-]+?)(?: (?:been )?(?:reliable|unreliable|playing up))?")
_SILENT = _rx(rf"(?:which|what) {_THINGS} (?:is|are)(?:n't| not) (?:responding|answering|online|connected|working)|(?:which|what) {_THINGS} (?:is|are) (?:offline|unavailable|not responding|dead)|what(?:'s| is)(?:n't| not) responding|what isn't responding|(?:is|are) (?:anything|any {_THINGS}) (?:offline|unavailable|not responding|dead)")
_CONTROLLED = frozenset("light switch fan climate media_player cover lock vacuum humidifier valve alarm_control_panel camera".split())
_SENT = ("home_assistant_call_service", "home_assistant_media_control")


def _last_sent(siris: "SirisAI", conversation_id: str, now: datetime | None = None) -> list[tuple[str, dict[str, Any], Any]]:
    """The home commands of the last turn that sent any, if that was only just now."""
    out: list[tuple[str, dict[str, Any], Any]] = []
    now = now or datetime.now(UTC)
    for m in reversed(siris.conversation.get_messages(conversation_id)[-40:]):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > STILL or m["role"] == "user" and out:
            break
        name = str(m.get("tool_name") or "")
        if m["role"] == "tool" and name in _SENT and siris.tools.get(name) is not None:
            try:
                output = json.loads(m.get("content") or "null")
            except ValueError:
                output = None
            if not (isinstance(output, dict) and output.get("error")):
                out.append((name, dict(m.get("tool_arguments") or {}), output))
    return out[::-1]


def question(siris: "SirisAI", conversation_id: str | None, text: str) -> Instant | None:
    """"Did that work?", about the last thing done in this conversation."""
    if not conversation_id or not _DID_IT.match(text):
        return None
    sent = _last_sent(siris, conversation_id)
    if not sent:
        return None

    def say() -> str:
        said, fine = [], True
        for name, arguments, output in sent[-3:]:
            try:
                check = siris.tools.get(name).verify(arguments, output)  # type: ignore[union-attr]
            except NotImplementedError:
                raise _Miss from None
            fine = fine and check.verified
            said.append(check.detail.rstrip("."))
        words = ", and ".join([said[0], *(s[:1].lower() + s[1:] for s in said[1:])])
        return f"{'Yes' if fine else 'Not yet'}: {words[:1].lower() + words[1:]}."

    return Instant([], say)


def _missing(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.household import missed

    if siris.tools.get("device_reliability") is None:
        return None

    def say(found: Any) -> str:
        rows = _rows(found.get("devices"))
        if not rows:
            return "Nothing that I know of: everything I've asked for in the last four weeks has worked the first time." if found.get("counted") else "I can't tell yet: I've only just started counting. Ask me again in a few days."
        more = f" {len(rows) - 4} others missed something too." if len(rows) > 4 else ""
        return "In the last four weeks: " + " ".join(missed.line(r) for r in rows[:4]) + more

    return Instant([("device_reliability", {})], say)


def _how_reliable(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify
    from app.household import missed

    if not re.search(r"\b(?:un)?reliable\b|\bplaying up\b", m.group(0), re.I) or siris.tools.get("device_reliability") is None:
        return None
    named = clarify.matching(clarify.states(siris), m.group("name"), tuple(_CONTROLLED))
    if len(named) != 1:
        return None

    def say(found: Any) -> str:
        row = next((r for r in _rows(found.get("devices")) if r["entity_id"] == named[0]["entity_id"]), None)
        return missed.line(row) if row else f"The {clarify.label(named[0])} hasn't missed anything I've asked it in the last four weeks."

    return Instant([("device_reliability", {})], say)


def _silent(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    states = clarify.states(siris)
    if not states:
        return None
    gone = clarify.one_each([s for s in states if s["entity_id"].split(".", 1)[0] in _CONTROLLED and s.get("state") == "unavailable"])
    names = sorted({clarify.label(s) for s in gone}, key=str.lower)
    if not names:
        return Instant([], lambda: "Everything in Home Assistant is responding.")
    return Instant([], lambda: f"{_some([f'the {n}' if i else f'The {n}' for i, n in enumerate(names)], 8)} {'isn' if len(names) == 1 else 'aren'}'t responding.")


_THERE = _rx(r"(?:is|are) (?:the |my )?(?P<name>[\w' \-]+?) (?:responding|answering|online|offline|connected|unavailable)(?: now| at the moment| again)?")


def _there(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    named = clarify.matching(clarify.states(siris), m.group("name"), tuple(_CONTROLLED))
    if len(named) != 1:
        return None
    gone, name = named[0].get("state") == "unavailable", clarify.label(named[0])
    are = clarify.is_are(name)
    return Instant([], lambda: f"No, the {name} {are}n't responding." if gone else f"Yes, the {name} {are} responding.") if "offline" not in m.group(0) and "unavailable" not in m.group(0) else \
        Instant([], lambda: f"Yes, the {name} {are} offline." if gone else f"No, the {name} {are} responding.")


SHAPES = [("there", _THERE, _there), ("missing", _MISSING, _missing), ("how reliable", _HOW_RELIABLE, _how_reliable), ("silent", _SILENT, _silent)]

__all__ = ["SHAPES", "question"]
