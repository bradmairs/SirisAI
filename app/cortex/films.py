"""A film or show's facts, without the model (4.134.0): "how long is Dune?", "who's in Heat?", "is Andor any good?",
"what's Severance about?". "How long is the drive?" and "who's in the kitchen?" look the same, so a title has to be in the
library, or be called a film or a show.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _join, _Miss, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_T = r"(?:the (?P<{0}k>film|movie|show|series|tv show) )?(?P<{0}>[\w][\w' :&!,.\-]{{0,59}}?)"
_LONG = _rx(rf"how long (?:is|does) {_T.format('t')}(?: (?:run|go)(?: for)?)?|what(?:'s| is) the (?:running time|runtime|length) of {_T.format('u')}")
_CAST = _rx(rf"who(?:'s| is| was| stars| acts| plays) in {_T.format('t')}|who (?P<by>directed|made) {_T.format('u')}")
_GOOD = _rx(rf"(?:is|was) {_T.format('t')} (?:any good|good|worth (?:watching|a watch|seeing)|supposed to be good)|what(?:'s| is) {_T.format('u')} rated|what(?:'s| is) the rating (?:for|of) {_T.format('v')}|how (?:good|well rated) is {_T.format('w')}")
_ABOUT = _rx(rf"what(?:'s| is) {_T.format('t')} about|what happens in {_T.format('u')}")
_SEASONS = _rx(rf"how many (?:seasons|series) (?:of {_T.format('t')} (?:are there|have there been|is there)(?: now| so far)?|(?:are there (?:of|in|for)|does|has|did) {_T.format('u')}(?: have| got| had| run for)?(?: now| so far)?)|(?:has|is) {_T.format('v')} (?:finished for good|ended|over for good|been cancelled)")
_NOT_ONE = re.compile(r"^(?:it|that|this|he|she|they|my|the (?:house|kitchen|lounge|drive|trip|way|walk|meeting|day|week)|today|tomorrow|everyone|anyone|someone|there|here|you|i|we)\b", re.I)


def _title(siris: "SirisAI", m: re.Match[str]) -> str | None:
    from app.media import title_facts

    got = m.groupdict()
    name = next((k for k in ("t", "u", "v", "w") if got.get(k)), None)
    if name is None or siris.tools.get("title_facts") is None or _NOT_ONE.match(got[name]):
        return None
    title = got[name].strip(" ,.")
    # Only a show has seasons, so one that isn't in the library is looked up, not guessed at by the model (4.137.3).
    show = m.re is _SEASONS and name in ("t", "u") and not re.search(r"\b(?:year|football|sport|afl|nfl|nba|ipl)\b", title, re.I)
    return title if show or got.get(f"{name}k") or title_facts.known(siris, title) else None


def _called(r: dict[str, Any]) -> str:
    return f"{r['title']}{f' ({r["year"]})' if r.get('year') else ''}"


def _build(tell: Any) -> Any:
    def build(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
        title = _title(siris, m)
        if title is None:
            return None

        def say(r: Any) -> str:
            if r.get("error"):
                raise _Miss
            said = tell(r, m)
            if not said:
                raise _Miss
            return str(said)

        return Instant([("title_facts", {"title": title, **({"kind": "show"} if m.re is _SEASONS else {})})], say)   # Radarr has a film called Andor too

    return build


def _how_long(r: dict[str, Any], m: re.Match[str]) -> str | None:
    if not r.get("minutes"):
        return None
    hours, over = divmod(int(r["minutes"]), 60)
    said = " and ".join(p for p in (f"{hours} hour{'s' if hours > 1 else ''}" if hours else "", f"{over} minute{'' if over == 1 else 's'}" if over else "") if p)
    return f"{_called(r)} runs for {said}." if r["kind"] == "film" else f"{_called(r)} has episodes of about {said}{f', over {r["seasons"]} seasons' if (r.get('seasons') or 0) > 1 else ''}."


def _who(r: dict[str, Any], m: re.Match[str]) -> str | None:
    if m.group("by"):
        return f"{_called(r)} was directed by {r['director']}." if r.get("director") else None
    cast = r.get("cast") or []
    return f"{_called(r)} has {_join([p['name'] + (f' as {p["as"]}' if p.get('as') else '') for p in cast[:4]])}." if cast else None


def _any_good(r: dict[str, Any], m: re.Match[str]) -> str | None:
    rating = r.get("rating")
    if not rating or rating["votes"] and rating["votes"] < 20:
        return None
    score = rating["score"]
    lead = "People love it" if score >= 8 else "People like it" if score >= 7 else "It's middling" if score >= 5.8 else "Not many people rate it"
    return f"{lead}: {_called(r)} scores {score:g} out of 10{f' on {rating["site"]}' if rating['site'] else ''}."


def _plot(r: dict[str, Any], m: re.Match[str]) -> str | None:
    about = str(r.get("about") or "").strip()
    if len(about) < 20:
        return None
    short = re.match(r"^.{40,320}?[.!?](?=\s|$)", about, re.S)
    genres = f" ({', '.join(g.lower() for g in r['genres'][:2])})" if r.get("genres") else ""
    return f"{_called(r)}{genres}: {(short.group(0) if short else about[:320]).strip()}"


def _seasons(r: dict[str, Any], m: re.Match[str]) -> str | None:
    if r["kind"] != "show" or not r.get("seasons"):
        return None
    n = r["seasons"]
    return f"{_called(r)} {'has finished, after' if r['ended'] else 'has'} {n} season{'' if n == 1 else 's'}{'' if r['ended'] else ' so far, and isn' + chr(39) + 't finished'}."


_HOW_MANY = _rx(r"how many (?P<k>films|movies|shows|tv shows|series) (?:do (?:i|we) have|have (?:i|we) got|are there)(?: (?:on plex|in (?:the|my) library))?")


def _how_many(siris: "SirisAI", m: re.Match[str]) -> Instant:
    films = m.group("k").lower() in ("films", "movies")

    def say(rows: Any) -> str:
        if not isinstance(rows, list):
            raise _Miss
        if not films:
            return f"{len(rows):,} show{'' if len(rows) == 1 else 's'} in Sonarr."
        have = sum(bool(r.get("has_file")) for r in rows)
        return f"{have:,} film{'' if have == 1 else 's'}{f', and {len(rows) - have:,} more on the way or wanted' if len(rows) > have else ''}."

    return Instant([("radarr_list_movies" if films else "sonarr_list_series", {})], say)


SHAPES = [("how many titles", _HOW_MANY, _how_many), ("seasons", _SEASONS, _build(_seasons)), ("how long a film", _LONG, _build(_how_long)), ("who is in it", _CAST, _build(_who)), ("any good", _GOOD, _build(_any_good)), ("what it is about", _ABOUT, _build(_plot))]

__all__ = ["SHAPES"]
