"""What you've watched, without the model (4.129.0): "have I seen Dune?", "when did I last watch The Office?", "what was I
watching last night?", "what haven't I finished?". From Tautulli's record of what was played on Plex."""

from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _day, _join, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_T = r"(?P<{0}>[\w'’:,.&!\- ]{{2,60}}?)"
_WHO = r"(?P<{0}>i|we|[a-z][a-z\-]+)"
_SEEN = _rx(rf"(?:have|has) {_WHO.format('w')} (?:ever |already )?(?:seen|watched|finished(?: watching)?) (?:the (?:film|movie|show|series) )?{_T.format('t')}(?: (?:yet|before|already))?"
            rf"|did {_WHO.format('w2')} (?:ever )?(?:watch|see|finish(?: watching)?) (?:the (?:film|movie|show|series) )?{_T.format('t2')}(?: yet)?")
_LAST = _rx(rf"when (?:did {_WHO.format('w')} (?:last |first )?(?:watch|see)|was the last time {_WHO.format('w2')} (?:watched|saw)) {_T.format('t')}(?: last)?")
_UP_TO = _rx(rf"(?:where|what episode|which episode) (?:am i|are we|was i|were we) (?:up to|at|on) (?:in|on|with|of) {_T.format('t')}|what episode of {_T.format('t2')} (?:am i|are we|was i) (?:up to|on|at)")
_WHEN = r"(?P<when>last night|yesterday|tonight|today|(?:on |last )?(?:mon|tues|wednes|thurs|fri|satur|sun)day(?: night)?)"
_WHAT = _rx(rf"what (?:(?:movie|film|show|series|episode) )?(?:was i|were we|did (?:i|we)|have (?:i|we)(?: been)?)(?: watch(?:ing|ed)?)(?: on (?:plex|(?:the )?(?:tv|telly)))? {_WHEN}")
_UNFINISHED = _rx(r"what (?:haven't|have) (?:i|we)(?: not)? finished(?: watching)?|what (?:am i|are we) (?:part ?way|half ?way|in the middle of)(?: through)?(?: watching)?|what (?:should|can|do) (?:i|we) (?:need to |have to )?finish(?: watching)?|what (?:did|have) (?:i|we) (?:start(?:ed)?)(?: watching)? (?:and|but) (?:not |never |didn't |haven't )finish(?:ed)?")
_NOT_ONE = re.compile(r"^(?:it|that|this|them|him|her|you|me|everything|anything|something|someone|anyone|my .+|the (?:news|weather|time|message|email|kids?|dog|cat|game|match|doctor|dentist|bins?|dishes)|dinner|breakfast|lunch|work)\b", re.I)


def _who(m: re.Match[str]) -> str | None:
    said = next((v for k, v in m.groupdict().items() if k.startswith("w") and k != "when" and v), "i").lower()
    return "me" if said in ("i", "we") else None if said in ("you", "he", "she", "they", "anyone", "someone", "everyone", "it", "that") else said


def _title(m: re.Match[str]) -> str:
    return next((v for k, v in m.groupdict().items() if k.startswith("t") and v), "").strip(" ,.")


def _on(siris: "SirisAI", stamp: float) -> str:
    now = _now(siris)
    at = datetime.fromtimestamp(float(stamp), now.tzinfo)
    far = "" if abs((now.date() - at.date()).days) < 300 else f" {at.year}"
    return f"{_day(at.date(), now.date())}{far}"


def _part(row: dict[str, Any]) -> str:
    return f"season {row['season']} episode {row['episode']}" + (f", {row['episode_title']}," if row.get("episode_title") else "") if row.get("season") and row.get("episode") else str(row.get("episode_title") or "one episode")


def _ask(siris: "SirisAI", m: re.Match[str], about: str) -> Instant | None:
    title, who = _title(m), "me" if about == "up to" else _who(m)
    if who is None or not title or _NOT_ONE.match(title) or re.search(r"\b(?:last night|yesterday|today|tonight|this (?:week|morning)|last week|on \w+day)$", title, re.I):
        return None

    def say(found: Any) -> str | None:
        name = "You" if who == "me" else who.capitalize()
        have, has = ("you've", "you haven't") if who == "me" else (f"{name} has", f"{name} hasn't")
        if found.get("found") is False:
            return None   # nobody on Plex by that name: the model may know what's meant
        rows = found["plays"]
        if not rows:
            if about == "seen" and " " not in title and title.islower():
                return None   # "have I seen snow?"
            return f"Not on Plex, as far as Tautulli's record goes: {has} watched {title} there."
        last = rows[0]
        when = _on(siris, last["date"])
        if last.get("show"):
            if about == "up to":
                ahead = "" if last["finished"] else f" {last['percent']}% of it is watched." if last.get("percent") else ""
                return f"{last['show']}: the last you watched was {_part(last)} {when}.{ahead}".replace(",.", ".").replace(", ,", ",")
            n = found["episodes"]
            if about == "seen" and re.search(r"\bfinish", m.group(0), re.I):   # NEXT_VERSION: how many there are isn't in Tautulli's record
                return f"{have[0].upper() + have[1:]} watched {n} episode{'s' if n != 1 else ''} of {last['show']}, up to {_part(last)} {when}.".replace(",.", ".")
            return f"{'Yes, ' if about == 'seen' else ''}{have if about == 'seen' else have[0].upper() + have[1:]} watched {n} episode{'s' if n != 1 else ''} of {last['show']}. The last was {_part(last)} {when}."
        done = next((r for r in rows if r["finished"]), None)
        if done is None:
            return f"{'Only part of it: ' if about == 'seen' else ''}{name} watched {last['percent']}% of {last['title']} {when}{'' if about == 'seen' else ', and did not finish it'}."
        again = f" {found['times']} times in all." if found["times"] > 1 else ""
        return f"{'Yes, ' if about == 'seen' else ''}{name if about != 'seen' else name.lower() if who == 'me' else name} watched {done['title']} {_on(siris, done['date'])}.{again}"

    return Instant([("tautulli_watched", {"title": title, "user": who})], say)


def _what(siris: "SirisAI", m: re.Match[str]) -> Instant:
    from app.cortex import back_then

    start, end, said = back_then.stretch(_now(siris), re.sub(r"^(?:on|last) (?=\w+day)", "", m.group("when").lower()))

    def say(found: Any) -> str:
        rows = [r for r in (found["history"] if isinstance(found, dict) else found) if r.get("date") and start.timestamp() <= float(r["date"]) < end.timestamp()]
        if not rows:
            return f"Nothing on Plex {said}, as far as Tautulli's record goes."
        out: dict[str, list[Any]] = {}
        for r in reversed(rows):
            out.setdefault(str(r.get("show") or r["title"]), []).append(r)
        first = datetime.fromtimestamp(float(rows[-1]["date"]), _now(siris).tzinfo)
        lines = [f"{name}, season {rs[-1]['season']} episode {rs[-1]['episode']}" if len(rs) == 1 and rs[0].get("season") else f"{len({r['title'] for r in rs})} episodes of {name}" if rs[0].get("show") and len({r['title'] for r in rs}) > 1 else name for name, rs in out.items()]
        return f"{_join(lines[:6])}, from about {_clock(first)}."

    return Instant([("tautulli_recent_history", {"length": 60, "user": "me"})], say)


def _unfinished(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = [r for r in found["suggestions"] if "part-way" in (r.get("why") or "")]
        return f"You're part-way through {_join([str(r.get('show') or r['title']) for r in rows[:8]])}." if rows else "Nothing on Plex is part-watched."

    return Instant([("plex_suggest", {"kind": "any", "count": 15})], say)


SHAPES = [("watched when", _WHAT, _what), ("unfinished", _UNFINISHED, _unfinished), ("up to", _UP_TO, lambda s, m: _ask(s, m, "up to")), ("last watched", _LAST, lambda s, m: _ask(s, m, "last")), ("seen", _SEEN, lambda s, m: _ask(s, m, "seen"))]
