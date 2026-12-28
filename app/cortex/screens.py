"""Films and shows, answered and fetched as asked (4.104.0).

"Download Dune", "get season 2 of Severance", "add Andor to Sonarr", "is Dune downloaded yet?", "when's the next episode of
Andor?", "do we have Heat?", "what's new on Plex?", "what is Sam watching?" and "what did Sam watch last night?". These took a
model four tool calls in the right order, and a small one lost its way.

Something new is always asked first, by its name and year. Something already followed is only looked for again.
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex.instant import Instant, _count, _day, _join, _Miss, _now, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan, Question

LIBRARY_SECONDS = 60
_kept: dict[tuple[int, str], tuple[float, list[dict[str, Any]]]] = {}

_NOBODY = frozenset("he she they we you it i everyone anyone everybody anybody people that this someone who dinner".split())
_NOT_A_TITLE = re.compile(r"^(?:it|that|this|them|those|these|one|some|any|all|everything|something|more|again|(?:my|our|your|his|her|their|any|some|to|for|about|like|with|that|where|which|starring) .+|(?:the |latest |new )*(?:updates?|file|app|report|photos?|pictures?|news|weather|games?|apps?|pdf|attachment|invoice|email|update for .+))$", re.I)
# Said about the kitchen or the house far more often than about the film.
_THINGS = frozenset("milk bread eggs butter cheese water power heat internet time wifi coffee tea sugar rice salt oil food dinner lunch rain signal mail post news company guests plans batteries juice".split())
_NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")


def _norm(title: str) -> str:
    plain = re.sub(r"[^a-z0-9]+", " ", str(title).lower().replace("&", " and ").replace("'", "").replace("\u2019", "")).strip()
    return re.sub(r"^(?:the|a|an) (?=\S)", "", plain)


def _split_year(title: str) -> tuple[str, int | None]:
    m = re.match(r"^(?P<t>.+?),? (?:\(|from )?(?P<y>(?:19|20)\d\d)\)?$", title.strip())
    return (m.group("t"), int(m.group("y"))) if m else (title.strip(), None)


def _client(siris: "SirisAI", kind: str) -> Any:
    return getattr(siris.tools.get("radarr_list_movies" if kind == "film" else "sonarr_list_series"), "_client", None)


_unread: dict[tuple[int, str], float] = {}   # NEXT_VERSION: when it last didn't answer, so "not here" isn't said of a library nobody read


def _library(siris: "SirisAI", kind: str) -> list[dict[str, Any]]:
    """What Radarr or Sonarr follows, asked at most once a minute; [] when it isn't set up or isn't answering."""
    client = _client(siris, kind)
    if client is None:
        return []
    key, now = (id(client), kind), time.monotonic()
    if key in _kept and now - _kept[key][0] < LIBRARY_SECONDS:
        return _kept[key][1]
    try:
        rows = client.list_movies() if kind == "film" else client.list_series()
    except Exception:  # noqa: BLE001 - the other one may still know it
        _unread[key] = now
        return []
    _unread.pop(key, None)
    _kept[key] = (now, rows)
    return rows


def _owned(siris: "SirisAI", title: str, kind: str | None = None) -> list[dict[str, Any]]:
    """The followed film or show of exactly that name, each with `kind`."""
    name, year = _split_year(title)
    out = []
    for each in ("film", "show"):
        if kind in (None, each):
            rows = [r for r in _library(siris, each) if _norm(r.get("title") or "") in (_norm(title), _norm(name))]
            rows = [r for r in rows if year is None or _norm(r["title"]) == _norm(title) or r.get("year") == year]
            out += [{**r, "kind": each} for r in rows]
    return out


def _called(row: dict[str, Any]) -> str:
    return str(row["title"]) + (f" ({row['year']})" if row.get("year") else "")


def _forget(siris: "SirisAI") -> None:
    """After adding something, "is it downloaded yet?" has to know of it."""
    _kept.clear()


# ---- fetching ----

_VERB = r"(?P<verb>download|grab|get|find|fetch|add)(?: me| us)?"
_KIND = r"film|movie|show|series|tv show|tv series"
_GET = _rx(rf"(?:(?:can|could|would) you )?{_VERB} (?:the |a )?(?:(?P<kind>{_KIND}) )?(?:called |named )?(?P<t>.{{1,70}}?)(?: (?P<kind2>{_KIND}))?"
           r"(?: (?:to|on|onto|in|from|with|using) (?:my |the |our )?(?P<where>radarr|sonarr|plex|movies|films|shows|tv shows|film library|movie library))?")
_SEASON = _rx(rf"(?:(?:can|could|would) you )?{_VERB} (?:the )?(?:(?P<new>new|newest|latest|last) season|season (?P<n>\d{{1,2}}|{'|'.join(_NUMBERS)})|(?P<nth>{'|'.join(_ORDINALS)}) season) of (?P<t>.{{1,70}}?)"
              rf"|(?:(?:can|could|would) you )?{_VERB.replace('<verb>', '<verb2>')} (?P<t2>.{{1,70}}?),? season (?P<n2>\d{{1,2}}|{'|'.join(_NUMBERS)})")


def _which_season(m: re.Match[str]) -> int | None:
    """The season's number; None is the newest there is."""
    said = (m.group("n") or m.group("n2") or "").lower()
    if m.group("nth"):
        return _ORDINALS.index(m.group("nth").lower()) + 1
    return (int(said) if said.isdigit() else _NUMBERS.index(said) + 1) if said else None


def _meant(m: re.Match[str]) -> tuple[str, str | None, bool] | None:
    """(title, film or show, whether it's plainly about one of those) from "get the film Heat"."""
    title = m.group("t").strip(" ,\"'")
    word = (m.group("kind") or m.group("kind2") or "").lower()
    where = (m.group("where") or "").lower()
    kind = "film" if word in ("film", "movie") or where in ("radarr", "movies", "films", "film library", "movie library") else "show" if word or where in ("sonarr", "shows", "tv shows") else None
    sure = bool(word or where)
    if _NOT_A_TITLE.match(title) or not sure and m.group("verb").lower() not in ("download", "grab"):
        return None
    return title, kind, sure


def _offered(siris: "SirisAI", title: str, kind: str | None, sure: bool) -> list[dict[str, Any]]:
    """What Radarr and Sonarr find by that name: the exact title of each kind, or the closest when it's plainly one of those."""
    name, year = _split_year(title)
    found: list[dict[str, Any]] = []
    close: list[dict[str, Any]] = []
    for each in ("film", "show"):
        client = _client(siris, each)
        if kind not in (None, each) or client is None:
            continue
        rows = [{**r, "kind": each} for r in (client.lookup_movie(title) if each == "film" else client.lookup_series(title)) if r.get("title") and r.get("tmdb_id" if each == "film" else "tvdb_id")]
        exact = [r for r in rows if _norm(r["title"]) == _norm(title) or _norm(r["title"]) == _norm(name) and r.get("year") == year]
        found += exact[:1]
        close += [r for r in rows if _norm(name) in _norm(r["title"])][:1]
    return found or (close[:1] if sure else [])


def _adding(siris: "SirisAI", row: dict[str, Any]) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    usual = _client(siris, row["kind"]).usual()
    if usual is None:
        return None
    _forget(siris)
    film = row["kind"] == "film"
    arguments = {"tmdb_id" if film else "tvdb_id": row["tmdb_id" if film else "tvdb_id"], "title": row["title"], "quality_profile_id": usual[0], "root_folder_path": usual[1],
                 "search_now": True, **({"year": row["year"]} if row.get("year") else {})}
    return QuickPlan("radarr_add_movie" if film else "sonarr_add_series", arguments, f"Done, {_called(row)} is added and I'm looking for it.")


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """Getting a film, a show or a season of one, for app/cortex/quick.py."""
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan

    if siris.tools.get("radarr_add_movie") is None and siris.tools.get("sonarr_add_series") is None:
        return None
    m = _SEASON.match(text)
    if m is not None:
        shows = _owned(siris, (m.group("t") or m.group("t2")).strip(), "show")
        if len(shows) != 1:
            new = _offered(siris, (m.group("t") or m.group("t2")).strip(), "show", True) if not shows else []
            return _adding(siris, new[0]) if new else None
        season = _season(siris, shows[0], _which_season(m))
        if season is None or season["have"] >= max(season["aired"], 1):
            return None   # said by _already
        return QuickPlan("sonarr_search_series", {"series_id": shows[0]["id"], "season": season["season"]}, f"Okay, I'm looking for season {season['season']} of {shows[0]['title']}.")
    m = _GET.match(text)
    meant = _meant(m) if m is not None else None
    if meant is None:
        return None
    title, kind, sure = meant
    owned = _owned(siris, title, kind)
    if len(owned) > 1:
        return None
    if owned:
        row = owned[0]
        if row["kind"] == "show":
            return QuickPlan("sonarr_search_series", {"series_id": row["id"]}, f"You're already following {row['title']}. I'm looking for any episodes you don't have.")
        if row.get("has_file") or _progress(siris, row):
            return None   # said by _already
        return QuickPlan("radarr_search_movie", {"movie_id": row["id"]}, f"{_called(row)} is on your list but isn't here yet. I'm looking for it again.")
    found = _offered(siris, title, kind, sure)
    plans = [p for p in (_adding(siris, r) for r in found) if p is not None]
    if len(plans) < 2:
        return plans[0] if plans else None
    return Question([Option(f"{'film' if r['kind'] == 'film' else 'show'}, {_called(r)}", p.tool, p.arguments, p.reply) for r, p in zip(found, plans, strict=True)],
                    text=f"The film {_called(found[0])} or the show {_called(found[1])}?")


def _season(siris: "SirisAI", show: dict[str, Any], number: int | None) -> dict[str, Any] | None:
    seasons = _client(siris, "show").seasons(show["id"])
    if number is None:
        return seasons[-1] if seasons else None
    return next((s for s in seasons if s["season"] == number), None)


def _already(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Asked to get something that's here, or on its way."""
    said = m.groupdict()
    if "nth" in said:
        shows = _owned(siris, (m.group("t") or m.group("t2")).strip(), "show")
        if len(shows) != 1:
            return None
        number = _which_season(m)
        season = _season(siris, shows[0], number)
        if season is None:
            return Instant([], lambda: f"I can't see a season {number} of {shows[0]['title']} yet.") if number else None
        if not season["aired"]:
            return Instant([], lambda: f"Season {season['season']} of {shows[0]['title']} isn't out yet.")
        return Instant([], lambda: f"You already have season {season['season']} of {shows[0]['title']}: {_count(season['have'], 'episode')}.") if season["have"] >= season["aired"] else None
    meant = _meant(m)
    owned = _owned(siris, meant[0], meant[1]) if meant else []
    if len(owned) != 1 or owned[0]["kind"] != "film":
        return None
    on_its_way = _progress(siris, owned[0])
    if on_its_way:
        return Instant([], lambda: f"{_called(owned[0])} is already downloading: {on_its_way}.")
    return Instant([], lambda: f"You already have {_called(owned[0])}.") if owned[0].get("has_file") else None


# ---- how it's going ----

def _left(queued: dict[str, Any]) -> float | None:
    """Minutes, from Radarr's "1.02:30:00"."""
    m = re.match(r"^(?:(\d+)\.)?(\d+):(\d\d):(\d\d)", str(queued.get("timeleft") or ""))
    return int(m.group(1) or 0) * 1440 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 60 if m else None


def _done(queued: dict[str, Any]) -> int | None:
    size, left = queued.get("size"), queued.get("sizeleft")
    return max(0, min(100, round(100 - 100 * float(left) / float(size)))) if size and left is not None else None


def loads(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The downloads, one row each, with what they're `called`. A season is one download with a row for each episode."""
    out: dict[str, dict[str, Any]] = {}
    for i, r in enumerate(rows):
        key = str(r.get("download_id") or f"row {i}")
        if key in out:
            out[key]["episodes"].add(r.get("episode"))
            out[key]["problem"] = out[key].get("problem") or r.get("problem")
        else:
            out[key] = {**r, "episodes": {r.get("episode")}}
    for r in out.values():
        show = r.get("show")
        if show and r.get("season") is not None:
            one = len(r["episodes"]) == 1 and r.get("episode") is not None
            r["called"] = f"{show} season {r['season']}" + (f" episode {r['episode']}" if one else "")
        else:
            r["called"] = str(show or r.get("name") or r.get("title") or "something")
    return list(out.values())


def _going(rows: list[dict[str, Any]]) -> str:
    """"60% done, about 20 minutes left", over all of these."""
    from app.cortex.everyday import _length

    if not rows:
        return ""
    whole = sum(float(r.get("size") or 0) for r in rows)
    done = _done({"size": whole, "sizeleft": sum(float(r.get("sizeleft") or 0) for r in rows)}) if whole else None
    times = [t for t in map(_left, rows) if t is not None]
    parts = [f"{done}% done" if done is not None else "", f"about {_length(max(times))} left" if times and max(times) >= 1 else ""]
    return ", ".join(p for p in parts if p) or str(rows[0].get("status") or "waiting")


def _queued(rows: list[dict[str, Any]], row: dict[str, Any]) -> list[dict[str, Any]]:
    key = "movie_id" if row["kind"] == "film" else "series_id"
    if any(r.get(key) is not None for r in rows):
        return [r for r in rows if r.get(key) == row.get("id")]
    return [r for r in rows if _norm(r.get("title") or "").startswith(_norm(row["title"]))]


def _progress(siris: "SirisAI", row: dict[str, Any]) -> str:
    try:
        return _going(_queued(_client(siris, row["kind"]).queue(), row))
    except Exception:  # noqa: BLE001 - only how far along it is
        return ""


_HERE_YET = _rx(r"(?:is|are|has|have) (?:the (?:film |movie |show )?)?(?P<t>.{1,60}?) (?:been |finished |done )?(?:downloaded|downloading|ready to watch|on plex)(?: yet)?|how long (?:until|till|before|for) (?:the (?:film |movie |show )?)?(?P<t2>.{1,60}?) (?:is |has |to )?(?:(?:been |finished )?download(?:ed|ing|s)?|ready|finished|done|here)"
                r"|how(?:'s| is) (?:the )?(?P<t3>.{1,60}?) download(?:ing)?(?: going| coming along)?|how(?:'s| is) the download of (?P<t4>.{1,60}?) going")
_GOING = _rx(r"how(?:'s| is| are|'re) (?:the |my )?downloads?(?: (?:going|coming along|doing|looking))?|how long (?:is |are )?(?:left |to go )(?:on|for) (?:the |my )?downloads?|(?:are|is|have|has) (?:the |my )?downloads? (?:done|finished|complete)(?: yet)?")


def _here_yet(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    title = next(v for k in ("t", "t2", "t3", "t4") if (v := m.group(k)))
    owned = _owned(siris, title.strip())
    if not owned:
        return None
    row = owned[0]

    def say(queue: Any) -> str:
        mine = _queued(_rows(queue), row)
        going = _going(mine)
        why = next((r["problem"] for r in mine if r.get("problem")), None)
        if why:
            return f"Not yet: {row['title']} is stuck, because {why}."
        if going:
            return f"{'Not yet' if row['kind'] == 'film' else 'Some of it is on its way'}: {row['title']} is {going}." if "%" in going else f"{row['title']} is in the queue: {going}."
        if row["kind"] == "film":
            return f"Yes, {_called(row)} is here." if row.get("has_file") else f"Not yet, and it isn't downloading. {_called(row)} is on your list, but no copy has been found."
        return _so_far(siris, row)

    return Instant([("radarr_queue" if row["kind"] == "film" else "sonarr_queue", {})], say)


def _so_far(siris: "SirisAI", show: dict[str, Any]) -> str:
    seasons = [s for s in _client(siris, "show").seasons(show["id"]) if s["aired"]]
    have, aired = sum(min(s["have"], s["aired"]) for s in seasons), sum(s["aired"] for s in seasons)
    if not have:
        return f"{show['title']} is on your list, but there are no episodes here yet."
    if have >= aired:
        return f"Yes, all {_count(len(seasons), 'season')} of {show['title']} so far." if len(seasons) > 1 else f"Yes, all of {show['title']} so far."
    missing = [str(s["season"]) for s in seasons if s["have"] < s["aired"]]
    return f"Yes, {have} of {aired} episodes of {show['title']}. The rest are from season{'s' if len(missing) > 1 else ''} {_join(missing)}."


def _all_going(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(films: Any, shows: Any) -> str:
        rows = loads([r for part in (films, shows) if part is not None for r in _rows(part)])
        if films is None and shows is None:
            raise _Miss
        if not rows:
            return "Nothing's downloading. It's all done."
        stuck = [r for r in rows if r.get("problem") or str(r.get("status") or "").lower() in ("warning", "failed", "paused", "error")]
        return f"{_count(len(rows), 'download')}, {_going(rows)}." + (f" {_count(len(stuck), 'is', 'are')} stuck: {_some([r['called'] for r in stuck], 2)}. Ask \"what's stuck?\" for why." if stuck else "")

    return Instant([("radarr_queue", {}), ("sonarr_queue", {})], say, optional=True)


# ---- what's here, and what's coming ----

_HAVE = _rx(r"(?:do|have) (?:we|i) (?:have|got) (?:the (?P<k>film|movie|show|series) )?(?P<t>.{2,60}?)(?: (?:downloaded|on (?:the )?server))?")
_NEXT = _rx(r"when(?:'s| is| does| will)? (?:the )?(?:next|new) (?:episode|season|one) of (?P<t>.{2,60}?)(?: (?:on|out|air|come out|coming out|due))?|when (?:is|does|will) (?P<t2>.{2,60}?) (?:be )?(?:back(?: on)?|come back|coming back|return(?:ing)?|come out|coming out|on next|air(?:ing)?(?: next)?|start again)"
            r"|(?:is there|are there|any) (?:a |any )?new (?:episodes?|season) of (?P<t3>.{2,60}?)(?: (?:yet|out|this week|out yet|tonight|today))?|(?:is there|are there|any) (?:a |any )?new (?P<t4>.{2,60}?) (?:episodes?|yet|tonight)(?: (?:yet|out|this week|tonight))?")
_NEW = _rx(r"what(?:'s| is| has|'s been| has been| was)? ?(?:been )?(?:new|added|just been added|recently added)(?: (?:on|to) (?:the )?(?:plex|server))?(?: (?:lately|recently|this week|today|to watch))?|(?:is there |has )?anything (?:new|been added|added) (?:on|to) plex(?: (?:lately|recently|this week|today))?|what's new on plex.*")
_SOON = _rx(r"(?:what|which|any)(?: new)? (?:movies|films)(?: are)?(?: there)? (?:coming (?:out|up|soon)|out)(?: (?:soon|this (?:week|month)|next month))?|what(?:'s| is) coming (?:out|up) on radarr")


def _have(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    title, word = m.group("t").strip(), (m.group("k") or "").lower()
    if not word and (_norm(title) in _THINGS or re.match(r"^(?:any|some|enough|a|an|the time|to|more|many|much)\b", title, re.I)):
        return None
    kind = None if not word else "film" if word in ("film", "movie") else "show"
    owned = _owned(siris, title, kind)
    if not owned:   # one plain word could be anything ("do we have candles?"), unless it's a show or it's plain what's meant
        plain = kind is None and " " not in title and not re.search(r"\b(?:downloaded|server)\W*$", m.group(0), re.I)
        return _not_here(siris, title, "show" if plain else kind)

    def say() -> str:
        said = [_so_far(siris, r) if r["kind"] == "show" else f"Yes, {_called(r)}." if r.get("has_file") else f"{_called(r)} is on your list, but isn't here yet." for r in owned[:2]]
        return " ".join(said)

    return Instant([], say)


def _not_here(siris: "SirisAI", title: str, kind: str | None) -> Instant | None:
    """4.105.2: a real film or show that isn't followed. The model answered with articles about it."""
    try:
        found = _offered(siris, title, kind, False)
    except Exception:  # noqa: BLE001 - Radarr or Sonarr not answering: the model's, as before
        return None
    if not found or any((c := _client(siris, k)) is None or (id(c), k) in _unread for k in ("film", "show") if kind in (None, k)):
        return None
    row = found[-1]   # a show before a film of the same name
    return Instant([], lambda: f"No, {_called(row)} isn't on the server. Say \"download {row['title']}\" and I'll find it.")


def _next(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    title = next(v for k in ("t", "t2", "t3", "t4") if (v := m.group(k))).strip()
    owned = _owned(siris, title)
    if not owned:
        return _not_here(siris, title, "show") if re.search(r"\bepisodes?\b|\bseason\b", m.group(0), re.I) else None
    row, today = owned[0], _now(siris).date()
    if row["kind"] == "film":
        def film(found: Any) -> str:
            dates = [r for r in _rows(found) if _norm(r.get("title") or "") == _norm(row["title"])]
            if row.get("has_file"):
                return f"It's out: you already have {_called(row)}."
            said = _released(siris, dates[0], today) if dates else None
            return f"{row['title']} is {said}." if said else f"I can't see a date for {row['title']} in the next six months."

        return Instant([("radarr_calendar", {"days_ahead": 180})], film)

    def say(found: Any) -> str:
        rows = sorted((r for r in _rows(found) if _norm(r.get("series_title") or "") == _norm(row["title"]) and str(r.get("air_date") or "") >= today.isoformat()), key=lambda r: (str(r["air_date"]), r.get("episode_number") or 0))
        if not rows:
            over = " It has finished." if row.get("status") == "ended" else ""
            return f"No new episode of {row['title']} is listed for the next four months.{over}"
        first, on = rows[0], date.fromisoformat(str(rows[0]["air_date"])[:10])
        same = [r for r in rows if r["air_date"] == first["air_date"]]
        what = f"season {first['season_number']}, episode {first['episode_number']}" if first.get("season_number") is not None and first.get("episode_number") is not None else "a new one"
        far = f", {on:%-d %B}" if (on - today).days > 6 else ""
        return f"The next {row['title']} is {_day(on, today)}{far}: {what}" + (f" and {len(same) - 1} more" if len(same) > 1 else "") + "."

    return Instant([("sonarr_calendar", {"days_ahead": 120})], say)


def _released(siris: "SirisAI", film: dict[str, Any], today: date) -> str | None:
    zone = clock.get_zone(siris.settings.timezone)
    said = []
    for key, words in (("in_cinemas", "in cinemas"), ("digital_release", "out to stream"), ("physical_release", "out on disc")):
        try:
            on = datetime.fromisoformat(str(film.get(key)).replace("Z", "+00:00")).astimezone(zone).date()
        except ValueError:
            continue
        if on >= today:
            said.append((on, f"{words} {_day(on, today)}" + (f", {on:%-d %B}" if (on - today).days > 6 else "")))
    return min(said)[1] if said else None


def _soon(siris: "SirisAI", m: re.Match[str]) -> Instant:
    today = _now(siris).date()

    def say(found: Any) -> str:
        said = [f"{r['title']} is {when}" for r in _rows(found) if r.get("title") and (when := _released(siris, r, today))]
        return f"{_some(said, 4)}." if said else "None of the films on your list come out in the next month."

    return Instant([("radarr_calendar", {"days_ahead": 31})], say)


def _new(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    text = m.group(0).lower()
    if not re.search(r"\b(?:plex|server|watch)\b", text):
        return None   # "what's new?"
    days = 1 if "today" in text else 7 if "this week" in text else 14

    def say(found: Any) -> str:
        shows = [f"{s['title']} ({_count(s['episodes'], 'episode')})" if s.get("episodes") else str(s["title"]) for s in found["shows"]]
        films = [_called(f) for f in found["films"]]
        when = "today" if days == 1 else "in the last week" if days == 7 else "in the last two weeks"
        if not shows and not films:
            return f"Nothing new on Plex {when}."
        return f"New on Plex {when}: " + " ".join(p for p in (f"films, {_some(films, 5)}." if films else "", f"{'S' if films else 's'}hows, {_some(shows, 5)}." if shows else "") if p)

    return Instant([("plex_recently_added", {"days": days})], say)


# ---- who's watching ----

_NOW = _rx(r"what(?:'s| is) (?P<name>[a-z][a-z'\-]+) watching(?: (?:right now|now|at the moment|on plex))*")
_THEN = _rx(r"(?:what did (?P<name>i|[a-z][a-z'\-]+) watch|did (?P<name2>i|[a-z][a-z'\-]+) watch (?:anything|something|plex))(?: on plex)? (?P<when>last night|yesterday|today|tonight|this week|this morning)(?: on plex)?")
_TOP = _rx(r"what(?:'s| is| was|'s been| has been) (?:the |our )?(?:most watched|most popular) (?P<k>film|movie|show|series|thing)(?: (?:on plex|this (?:week|month)|lately))*")


def _watching_now(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    who = m.group("name")
    if who.lower() in _NOBODY:
        return None

    def say(found: Any) -> str:
        if not isinstance(found, dict) or found.get("error") or "streams" not in found:
            raise _Miss
        name = str(found.get("user") or who.title())
        rows: list[str] = [f"{'has paused ' if s.get('state') == 'paused' else 'is watching '}{s['title']}" for s in _rows(found["streams"]) if s.get("title")]
        return f"{name} {_join(rows)}." if rows else f"{name} isn't watching anything on Plex."

    return Instant([("tautulli_current_activity", {"user": who})], say)


def _watched_then(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    who, when = (m.group("name") or m.group("name2")), m.group("when").lower()
    if who.lower() in _NOBODY - {"i"}:
        return None
    me, now = who.lower() == "i", _now(siris)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = {"last night": (midnight - timedelta(hours=7), midnight + timedelta(hours=5)), "yesterday": (midnight - timedelta(days=1), midnight), "tonight": (midnight + timedelta(hours=17), now),
                  "this week": (midnight - timedelta(days=now.weekday()), now)}.get(when, (midnight, now))

    def say(found: Any) -> str:
        if isinstance(found, dict) and found.get("error"):
            raise _Miss
        rows = _rows(found.get("history") or []) if isinstance(found, dict) else _rows(found)
        name = "You" if me else str((rows[0].get("name") if rows else None) or who.title())
        seen: dict[str, int] = {}
        for r in reversed(rows):
            if r.get("title") and r.get("date") and start <= datetime.fromtimestamp(int(r["date"]), now.tzinfo) < end:
                seen[str(r.get("show") or r["title"])] = seen.get(str(r.get("show") or r["title"]), 0) + (1 if r.get("show") else 0)
        if not seen:
            return f"{name} didn't watch anything on Plex {when}."
        return f"{name} watched {_some([f'{_count(n, "episode")} of {t}' if n else t for t, n in seen.items()], 5)} {when}."

    return Instant([("tautulli_recent_history", {"user": "me" if me else who, "length": 100})], say)


def _top(siris: "SirisAI", m: re.Match[str]) -> Instant:
    films = {"film": True, "movie": True, "show": False, "series": False}.get(m.group("k").lower())
    days = 7 if "this week" in m.group(0).lower() else 30

    def say(found: Any) -> str:
        said = []
        for stat, what, wanted in (("top_movies", "film", films is not False), ("top_tv", "show", films is not True)):
            rows: list[dict[str, Any]] = next((s["rows"] for s in _rows(found) if s.get("stat_id") == stat), [])
            if wanted and rows:
                plays = rows[0].get("total_plays")
                said.append(f"the {what} {rows[0]['title']}" + (f", played {_count(int(plays), 'time')}" if plays else ""))
        if not said:
            return "Nothing's been watched on Plex in that time."
        return f"In the last {'week' if days == 7 else 'month'}: {_join(said)}."

    return Instant([("tautulli_home_stats", {"days": days})], say)


SHAPES = [("season here", _SEASON, _already), ("film here", _GET, _already), ("downloads going", _GOING, _all_going), ("here yet", _HERE_YET, _here_yet), ("have it", _HAVE, _have), ("next episode", _NEXT, _next),
          ("new on plex", _NEW, _new), ("films soon", _SOON, _soon), ("watching now", _NOW, _watching_now), ("watched then", _THEN, _watched_then), ("most watched", _TOP, _top)]

__all__ = ["SHAPES", "command"]
