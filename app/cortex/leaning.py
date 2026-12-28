"""Questions that lean on what was just talked about (NEXT_VERSION).

"Have I seen Dune?" "Has Sam seen it?" "How far is Ballarat?" "And how long would it take to get there?" "When's the next
public holiday?" "And the one after that?" Each is put as whole questions it could stand for; carry_on.py uses the first
that SirisAI can answer by itself, and the rest are the model's, which reads the conversation.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.cortex.carry_on import _Turn

_IT = r"(?:that one|this one|it|that|this)"
_FILM = {"tautulli_watched": "title", "plex_search": "query", "radarr_search_movie": "query", "sonarr_search_series": "query", "radarr_add_movie": "title", "sonarr_add_series": "title"}
_WATCHED = re.compile(rf"^(?:and )?(?P<a>(?:have|has) [\w\-]+ (?:ever |already )?(?:seen|watched|finished(?: watching)?)|did [\w\-]+ (?:ever )?(?:watch|see|finish(?: watching)?)|when did [\w\-]+ (?:last |first )?(?:watch|see)"
                      rf"|(?:is|do (?:i|we) have|have (?:i|we) got)) {_IT}(?P<z> (?:yet|before|already|last|on plex))?$", re.I)
_UP_TO = re.compile(rf"^(?:and )?(?P<a>(?:where|what episode|which episode) (?:am i|are we|was i|were we) (?:up to|at|on))(?: (?:in|on|with|of) {_IT})?$", re.I)

_NAMED = re.compile(r"^(?:is|are|do (?:i|we) have|have (?:i|we) got) (?P<t>[\w' :&!-]{2,60}?) (?:on plex|downloaded|finished downloading|out yet)(?: yet)?$", re.I)

_GO = {"trip_time": "to", "weather_elsewhere": "place"}
_THERE = [   # what was said, and the same with {p} in it
    (re.compile(r"^how (?:far|far away) (?:is|'s) (?:it|that|there)(?: from (?:here|home))?$", re.I), ["how far is {p}"]),
    (re.compile(r"^how long(?:'s| is| (?:will|would|does) (?:it|that) take)(?: (?:it|that|the drive|the trip))?(?: (?:to (?:get|drive|go) there|from here|by car|to there))*$|^how long to (?:get|drive) there$", re.I), ["how long will it take to get to {p}"]),
    (re.compile(r"^(?P<a>(?:when|what time) (?:should|do|must|would) (?:i|we) (?:need to |have to )?(?:leave|go|set off))(?: (?:to (?:get|be) there|for (?:it|that)|then))?(?P<z> (?:by|for|at) .+)$", re.I), ["{a} to get to {p}{z}"]),
    (re.compile(r"^(?:when|what time) (?:should|do|must|would) (?:i|we) (?:need to |have to )?(?:leave|go|set off)(?: (?:to (?:get|be) there|for (?:it|that)|then))?$", re.I), ["when should i leave for {p}"]),
    (re.compile(r"^(?P<a>(?:when|what time) (?:will|would|do) (?:i|we)) (?:get|be|arrive) there(?P<z> if .+)$", re.I), ["{a} get to {p}{z}"]),
    (re.compile(r"^(?P<a>what(?:'s| is| will) the (?:weather|temperature|forecast)(?: be)?(?: like)?|how (?:hot|cold|warm) is it|is it raining|will it rain|what(?:'s| is) it like)(?: (?P<w>today|tomorrow))? (?:over |up |down )?there(?P<z> .+)?$", re.I), ["{a} in {p} {w}{z}"]),
]

_AFTER = re.compile(r"^(?:and |what about |when(?:'s| is) |so )*(?:the )?(?:one )?(?:(?:after|following)(?: (?:that|it|that one))?|next(?: one)?(?: after (?:that|it))?)$", re.I)
_LONG = re.compile(r"^(?:and )?(?:is|does|will) (?:it|that|that one)(?: (?:a|make|make it|mean|be|give us))?(?: a)? long weekend$", re.I)
_NTH = {None: 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5}

_THAN = re.compile(r"^(?:and )?is (?:it|that) (?P<how>warmer|hotter|colder|cooler) than (?:in )?(?:the |my )?(?P<b>[\w' ]+?)$", re.I)
_ROOM = re.compile(r"\b(?:temperature|hot|cold|warm|cool|warmer|cooler) .*?\b(?:in|of) (?:the |my )?(?P<r>[\w' ]+)$", re.I)

_NIGHT_BEFORE = re.compile(r"^(?:and |what about |how about )*(?:the )?night before(?: (?:that|last))?$", re.I)
_SLEPT = re.compile(r"\b(?:sleep|slept)\b", re.I)

_THEM = re.compile(r"\b(?:(?P<be>are|is) (?:they|he|she)|(?P<w>they|he|she)(?P<v>'re|'s|'ll)?|(?P<h>him|her|them))\b", re.I)
_WHOSE = re.compile(r"^(?:where(?:'s| is)|is|when will|how far(?: away)? is|how long until|when(?:'s| is)|has|did) (?P<n>[a-z][a-z\-]+)(?= |$)", re.I)


def _ran(turn: "_Turn") -> list[tuple[str, dict[str, Any], Any]]:
    """What was looked up in the last few minutes, the latest first."""
    from app.cortex import followed

    out, now = [], datetime.now(UTC)
    for m in reversed(turn.siris.conversation.get_messages(turn.conversation_id)[-24:]):
        at = datetime.fromisoformat(m["created_at"])
        if now - (at if at.tzinfo else at.replace(tzinfo=UTC)) > followed.STILL:
            break
        if m["role"] != "tool":
            continue
        try:
            arguments = m.get("tool_arguments") or {}
            arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
            result = json.loads(m.get("content") or "null")
        except ValueError:
            continue
        out.append((str(m.get("tool_name") or ""), arguments if isinstance(arguments, dict) else {}, result))
    return out


def _titles(turn: "_Turn") -> list[str]:
    """The film or show last talked about."""
    if (was := _NAMED.match(turn.said[-1].strip(" ?.!"))) and not re.fullmatch(_IT, was.group("t"), re.I):
        return [was.group("t")]
    for tool, arguments, result in _ran(turn):
        if tool in _FILM and (said := str(arguments.get(_FILM[tool]) or "").strip()):
            plays = result.get("plays") if isinstance(result, dict) else None
            return [str((plays[0].get("show") or plays[0].get("title")) if plays else said)]
    older = [w.group("t") for s in reversed(turn.said[:-1]) if (w := _NAMED.match(s.strip(" ?.!"))) and not re.fullmatch(_IT, w.group("t"), re.I)]
    return older[:1]


def _title(turn: "_Turn", text: str) -> list[str]:
    m = _WATCHED.match(text) or _UP_TO.match(text)
    if m is None:
        return []
    for name in _titles(turn):
        if m.re is _UP_TO:
            return [f"{m.group('a')} in {name}"]
        if re.match(r"(?:and )?(?:is|do|have (?:i|we) got)\b", m.group(0), re.I):
            return [f"is {name} on plex"] if (m.group("z") or "").strip().lower() == "on plex" or not m.group("z") and not re.match(r"(?:and )?is\b", m.group(0), re.I) else []
        return [f"{m.group('a')} {name}{m.group('z') or ''}"]
    return []


def _places(turn: "_Turn") -> list[str]:
    if was := re.search(r"^what(?:'s the)? time .*\bin (?P<p>[a-z][a-z .'\-]+)$", turn.said[-1].strip(" ?.!"), re.I):
        return [was.group("p")]
    for tool, arguments, result in _ran(turn):
        if tool in _GO and (to := str(arguments.get(_GO[tool]) or "").strip()) and to.lower() != "home":
            return [to]
        if tool == "calendar_find_event" and isinstance(result, list) and result and result[0].get("summary"):
            return [f"the {str(result[0]['summary']).lower()}"]
    return []


def _there(turn: "_Turn", text: str) -> list[str]:
    text = re.sub(r"^and ", "", text, flags=re.I)
    for shape, wholes in _THERE:
        if (m := shape.match(text)) is None:
            continue
        got = {"a": "", "z": "", "w": "", **{k: v or "" for k, v in m.groupdict().items()}}
        return [" ".join(w.format(p=p, **got).split()) for p in _places(turn) for w in wholes]
    return []


def _holiday(turn: "_Turn", text: str) -> list[str]:
    was = re.search(r"\b(?:(?P<n>2nd|3rd|4th|5th) )?next (?:public|bank|national) holiday\b", turn.said[-1], re.I)
    if was is None or not (_AFTER.match(text) or _LONG.match(text)):
        return []
    n = _NTH[(was.group("n") or "").lower() or None]
    if _LONG.match(text):
        return [f"is the {was.group(0).lower()} a long weekend"]
    more = next((k for k, v in _NTH.items() if v == n + 1), None)
    return [f"when is the {more} next public holiday"] if more else []


def _warmer(turn: "_Turn", text: str) -> list[str]:
    m, room = _THAN.match(text), _ROOM.search(turn.said[-1].strip(" ?.!"))
    if m is None or room is None or re.match(r"(?:usual|yesterday|normal|out(?:side)?$|it )", m.group("b"), re.I):
        return []
    return [f"is the {room.group('r')} {m.group('how')} than the {m.group('b')}"]


def _night(turn: "_Turn", text: str) -> list[str]:
    from app.cortex.instant import _now

    was = turn.said[-1]
    if not _NIGHT_BEFORE.match(text) or not _SLEPT.search(was):
        return []
    if re.search(r"\byesterday\b", was, re.I):
        return [f"how did i sleep on {_now(turn.siris).date() - timedelta(days=2):%A}"]
    if named := re.search(r"\bon (\w+day)\b", was, re.I):
        days = "monday tuesday wednesday thursday friday saturday sunday".split()
        if named.group(1).lower() in days:
            return [f"how did i sleep on {days[days.index(named.group(1).lower()) - 1].capitalize()}"]
        return []
    return ["how did i sleep yesterday"] if not re.search(r"\b(?:week|month|year)\b", was, re.I) else []


def _who(turn: "_Turn", text: str) -> list[str]:
    from app.household import phones

    if len(text.split()) > 9 or not (said := list(_THEM.finditer(text))):
        return []
    for was in reversed(turn.said):
        m = _WHOSE.match(was.strip(" ?.!"))
        if m is None or phones.person(turn.siris, m.group("n")) is None:
            continue
        name = m.group("n").capitalize()
        out = text
        for s in reversed(said):
            new = f"is {name}" if s.group("be") else name + ({"'re": " is", "'s": " is", "'ll": " will"}.get((s.group("v") or "").lower(), "") if s.group("w") else "")
            out = out[:s.start()] + new + out[s.end():]
        out = re.sub(r"\bbe back$", "be home", re.sub(r"^and ", "", out, flags=re.I), flags=re.I)
        return [out]
    return []


def ways(turn: "_Turn", text: str) -> list[str]:
    """The whole questions `text` could stand for, the likeliest first."""
    if not turn.said:
        return []
    for rule in (_title, _there, _holiday, _warmer, _night, _who):
        if found := rule(turn, text):
            return found
    return []


__all__ = ["ways"]
