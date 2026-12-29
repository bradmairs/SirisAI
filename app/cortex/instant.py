"""Everyday questions answered without the model (4.67).

"What's on tomorrow?", "will it rain?", "is the front door locked?", "what did Dom watch last?": a small model has to
pick the tool, fill in its arguments and then word the answer, and can slip at each step. These are recognised by
their shape, read straight from the same tool (same permissions, same audit log), and worded here from what it
returned. It's quicker, it's the same every time, and it works while the model is down.

Only a whole sentence of a known shape counts; anything else goes to the model as before. So does a question whose
tool isn't set up, fails, or returns something these can't word: nothing is said and the model takes over.

They're most of the starting "top 20" (app/evals/favourites.py), which are tested every night.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, available_timezones

import httpx

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_START = r"^\W*(?:(?:ok|okay|hey|hi|please|siris|sirisai|so|and)[, ]+)*(?:(?:can|could) you (?:please )?tell me |tell me )?"
_END = r"(?:[, ]+(?:please|siris|thanks))*\W*$"
_WHEN = r"(?P<when>today|tonight|tomorrow|this week|this weekend|(?:on |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"


@dataclass
class Instant:
    calls: list[tuple[str, dict[str, Any]]]
    say: Callable[..., str | None]
    optional: bool = False   # several calls: answer from whichever are set up
    skipped: list[int] = field(default_factory=list)
    offer: Callable[[], tuple[list[Any], str]] | None = None   # 4.88.0: what a "yes" would do, and the question (app/cortex/offer.py)
    as_is: bool = False   # 4.120.0: someone else's words, or ones already said: nothing is added (app/cortex/voiced.py)


class _Miss(Exception):
    """This can't be worded: leave it to the model."""


def _rx(body: str) -> re.Pattern[str]:
    return re.compile(_START + "(?:" + body + ")" + _END, re.I)


def _now(siris: "SirisAI") -> datetime:
    return clock.now_local(siris.settings.timezone)


def _join(items: list[str], last: str = "and") -> str:
    items = [i for i in items if i]
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}" if items else ""


def _some(items: list[str], most: int = 5) -> str:
    return _join(items) if len(items) <= most else f"{', '.join(items[:most])} and {len(items) - most} more"


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _rows(found: Any) -> list[dict[str, Any]]:
    if not isinstance(found, list) or any(not isinstance(r, dict) for r in found):
        raise _Miss
    return found


def _clock(at: datetime) -> str:
    return f"{at.hour % 12 or 12}{f':{at.minute:02d}' if at.minute else ''} {'am' if at.hour < 12 else 'pm'}"


def _day(d: date, today: date) -> str:
    gap = (d - today).days
    if gap in (0, 1, -1):
        return {0: "today", 1: "tomorrow", -1: "yesterday"}[gap]
    return f"{'on ' if 1 < gap < 7 else 'last ' if -7 < gap < 0 else 'on '}{d:%A}" + ("" if abs(gap) < 7 else f" {d.day} {d:%B}")


def _span(siris: "SirisAI", when: str) -> tuple[date, date, str]:
    """(first day, last day, how to say it)."""
    today = _now(siris).date()
    when = re.sub(r"^(?:on|this) (?=\w+day$)", "", when.lower().strip())
    if when in ("today", "tonight"):
        return today, today, when
    if when == "tomorrow":
        return today + timedelta(days=1), today + timedelta(days=1), "tomorrow"
    if when == "this week":
        return today, today + timedelta(days=6), "in the next week"
    if when == "this weekend":
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        if today.weekday() == 6:   # it's Sunday: the weekend is today
            return today, today, "today"
        return saturday, saturday + timedelta(days=1), "this weekend"
    ahead = (_DAYS.index(when) - today.weekday()) % 7
    return today + timedelta(days=ahead), today + timedelta(days=ahead), f"on {when.title()}"


# ---- calendar ----

def _unread(siris: "SirisAI") -> str:
    """4.91.0: a calendar that didn't answer is said. "Nothing on" used to mean "nothing I could see"."""
    missing = list(getattr(getattr(siris, "calendar", None), "unread", None) or [])
    return f" I couldn't read {_some(missing)}, so there may be more." if missing else ""


_CALENDAR = _rx(rf"what(?:'s| is| do i have| have i got| am i doing)(?: on| happening)?(?: (?:in |on )?my calendar| my calendar)?(?: for)? {_WHEN}"
                rf"|(?:do i have|have i got|is there|am i doing) (?:anything|something)(?: on)?(?: (?:in|on) my calendar)?(?: for)? {_WHEN.replace('<when>', '<when2>')}"
                rf"|what(?:'s| is)(?: (?:in|on))? my (?:calendar|schedule|day)(?: look(?:ing)? like)? {_WHEN.replace('<when>', '<when3>')}")


def _at(siris: "SirisAI", iso: str) -> tuple[date, datetime | None]:
    if len(iso) == 10:   # all day
        return date.fromisoformat(iso), None
    at = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if at.tzinfo is not None:
        at = at.astimezone(clock.get_zone(siris.settings.timezone))
    return at.date(), at


def _calendar(siris: "SirisAI", m: re.Match[str]) -> Instant:
    first, last, said = _span(siris, m.group("when") or m.group("when2") or m.group("when3"))
    today = _now(siris).date()

    def say(found: Any) -> str:
        days: dict[date, list[str]] = {}
        for e in _rows(found):
            if not e.get("start"):
                continue
            on, at = _at(siris, str(e["start"]))
            title = str(e.get("summary") or "something without a title").strip()
            goes_to = on
            if at is None and len(str(e.get("end") or "")) == 10:   # 4.105.2: visitors who came yesterday are still here tomorrow. It ends the day before `end`
                goes_to = max(on, date.fromisoformat(str(e["end"])) - timedelta(days=1))
            if first <= goes_to and on <= last and not (said == "tonight" and at is not None and at.hour < 17):
                more = f"until {_day(goes_to, today).removeprefix('on ')}" if first != last and goes_to > max(on, first) else "all day"   # "until Friday", "until Wednesday 13 January"
                days.setdefault(max(on, first), []).append(f"{title} at {_clock(at)}" if at else f"{title} ({more})")
        if not days:
            return f"Nothing {'else ' if first == today == last else ''}in your calendar {said}.{_unread(siris)}"
        if first == last:
            return f"{said[0].upper()}{said[1:]}: {_some(days[first], 8)}.{_unread(siris)}"
        return " ".join(f"{_day(d, today).removeprefix('on ').capitalize()}: {_some(what, 6)}." for d, what in sorted(days.items())) + _unread(siris)

    return Instant([("calendar_upcoming_events", {"days_ahead": (last - today).days + 1})], say)


# ---- weather ----

_WEATHER_NOW = _rx(r"what(?:'s| is) the (?:weather|temperature)(?: like)?(?: (?:right now|now|outside|at the moment|out there))*"
                   r"|how(?:'s| is) the weather(?: (?:right now|now|outside))?|how (?:hot|cold|warm) is it(?: (?:outside|right now|now))*|what(?:'s| is) it like (?:outside|out)")
_WEATHER = _rx(rf"what(?:'s| is|'ll| will) the (?:weather|forecast)(?: going to)?(?: be)?(?: like)?(?: for)? {_WHEN}|what(?:'s| is) {_WHEN.replace('<when>', '<when2>')}(?:'s)? weather")
_RAIN = _rx(rf"(?:will it|is it going to|is there going to be|is it likely to) rain(?: {_WHEN})?|(?:do|will|should) i (?:need|take|bring|pack) (?:an |my )?umbrella(?: {_WHEN.replace('<when>', '<when2>')})?")


def _weather_now(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if not isinstance(found, dict) or found.get("temperature_c") is None:
            raise _Miss
        return f"It's {round(found['temperature_c'])} °C outside" + (f" and {found['conditions']}" if found.get("conditions") else "") + "."

    return Instant([("weather_current", {})], say)


def _forecast(siris: "SirisAI", when: str, rain: bool) -> Instant:
    first, last, said = _span(siris, when)
    today = _now(siris).date()
    ahead = (last - today).days + 1

    def say(found: Any) -> str:
        days = [d for d in _rows(found) if first.isoformat() <= str(d.get("date") or "") <= last.isoformat()]
        if not days or any(d.get("high_c") is None for d in days):
            raise _Miss
        parts = []
        for d in days:
            chance = d.get("rain_chance_percent")
            name = _day(date.fromisoformat(d["date"]), today).removeprefix("on ")
            if rain:
                if chance is None:
                    raise _Miss
                likely = "Yes, probably" if chance >= 60 else "Maybe" if chance >= 30 else "Unlikely"
                mm = f", about {d['rain_mm']:g} mm" if chance >= 30 and d.get("rain_mm") else ""
                parts.append(f"{likely}: {chance}% chance {said if len(days) == 1 else name}{mm}.")
            else:
                low = f", low {round(d['low_c'])}" if d.get("low_c") is not None else ""
                wet = f", {chance}% chance of rain" if chance is not None and chance >= 20 else ""
                parts.append(f"{name[0].upper()}{name[1:]}: {d.get('conditions') or 'no description'}, high {round(d['high_c'])} °C{low}{wet}.")
        return " ".join(parts)

    return Instant([("weather_forecast", {"days": max(1, min(7, ahead))})], say)


# ---- the house ----

_LIGHTS = _rx(r"(?:what|which) lights are(?: still)? on(?: (?:right now|now|at the moment))?|(?:are|have i left)(?: there)? any (?:of the )?lights(?: still| left)? on(?: (?:right now|now))?|did i leave any lights on")
_SECURE = _rx(r"is (?:the house|everything|the place|home) (?:locked(?: up)?|secure|shut|closed)(?: up)?|is any(?:thing| doors?| windows?| doors? or windows?) (?:still |left )?(?:open|unlocked)|are (?:all )?the doors (?:locked|shut|closed)")
_IS_IT = _rx(r"(?:is|are) (?:the |my )?(?P<name>.+?) (?P<state>on or off|locked or unlocked|open or closed|on|off|open|closed|shut|locked|unlocked)(?: (?:right now|now|at the moment|currently))?")
_WHO = _rx(r"who(?:'s| is)(?: at)? home(?: (?:right now|now|at the moment))?|is any(?:one|body)(?: at)? home(?: (?:right now|now))?")
_IS_HOME = _rx(r"is (?P<name>[a-z][a-z'\-]+) (?:at )?home(?: (?:yet|right now|now))?|where(?:'s| is) (?P<name2>[a-z][a-z'\-]+)(?: (?:right now|now|at|at the moment))?")
_ALL_LIGHTS = _rx(r"(?:turn|switch) (?:off )?(?:all |all of )(?:the |my )?lights(?: off)?|(?:turn|switch) (?:the |my )?lights all off|all (?:the )?lights off")
_KINDS = {"on": ("light", "switch", "fan", "media_player", "climate"), "locked": ("lock",), "open": ("cover", "binary_sensor")}
_OPENINGS = {"door", "window", "garage_door", "opening"}


def _lights(siris: "SirisAI", m: re.Match[str]) -> Instant:
    from app.cortex import clarify

    def say(found: Any, switches: Any = None) -> str:
        on = [clarify.label(e) for e in clarify.lit([*_rows(found), *(_rows(switches) if switches is not None else [])])]
        return f"{_count(len(on), 'light')} on: {_some(on, 8)}." if on else "No, every light is off." if re.search(r"\bany\b", m.group(0), re.I) else "None. Every light is off."

    calls = [("home_assistant_list_entities", {"domain": "light"})]
    if any(s["entity_id"].startswith("switch.") for s in clarify.lit(clarify.states(siris))):   # a light on a smart plug
        calls.append(("home_assistant_list_entities", {"domain": "switch"}))
    return Instant(calls, say)


def _secure(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found.get("checked"):
            raise _Miss
        names = [str(x.get("name") or x.get("entity_id")) if isinstance(x, dict) else str(x) for x in found.get("open_openings") or []]
        unlocked = [str(x.get("name") or x.get("entity_id")) if isinstance(x, dict) else str(x) for x in found.get("unlocked_locks") or []]
        silent = [str(x) for x in found.get("cant_tell") or []]
        watched = found.get("watched") or {"openings": 1, "locks": 1}
        if not names and not unlocked and not silent:
            if not watched["openings"] and not watched["locks"]:
                return "I can't tell: Home Assistant has no locks, and no door or window sensors."
            if not watched["locks"]:
                return "The doors and windows with a sensor are shut. I can't tell if they're locked: Home Assistant has no locks."
            if not watched["openings"]:
                return "It's locked. I can't tell if anything's open: Home Assistant has no door or window sensors."
            return "Everything's shut and locked."
        return " ".join(p for p in (f"Open: {_some(names)}." if names else "", f"Unlocked: {_some(unlocked)}." if unlocked else "",
                                    f"I can't tell about {_some(silent)}: {'it isn' if len(silent) == 1 else 'they aren'}'t answering." if silent else "",
                                    "The rest is shut and locked." if silent and not names and not unlocked and all(watched.values()) else "") if p)

    return Instant([("house_status_check", {})], say)


_TV = re.compile(r"(?:tv|telly|television)", re.I)   # 4.105.2: the TV itself, not the lights behind it


def _is_it(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Is the bat symbol on?" for a name that's one thing in the house, or a few (each one is said)."""
    from app.cortex import clarify

    asked = m.group("state").lower().split()[0]
    kind = "on" if asked in ("on", "off") else "locked" if asked in ("locked", "unlocked") else "open"
    states = clarify.states(siris)
    tvs = [s for s in clarify.matching(states, "tv", ("media_player",)) if s["entity_id"].startswith("media_player.")] if kind == "on" and _TV.fullmatch(m.group("name").strip()) else []
    named = tvs or (clarify.aircon(states, m.group("name")) if kind == "on" else []) or clarify.matching(states, m.group("name"), _KINDS[kind])
    if kind == "open":
        named = [s for s in named if not s["entity_id"].startswith("binary_sensor.") or (s.get("attributes") or {}).get("device_class") in _OPENINGS]
    lights = len(named) > 4 and all(s["entity_id"].startswith("light.") for s in named)   # "are the lounge lights on?"
    if not named and kind == "locked" and len(m.group("name").split()) <= 3 and (locks := [clarify.label(s) for s in states if s["entity_id"].startswith("lock.")]) and re.search(r"\b(?:door|gate|garage)\b", m.group("name"), re.I):
        name = m.group("name")   # 4.121.0: the model, asked instead, said it was locked
        return Instant([], lambda: f"There's no lock on the {name} that I know of, only on {_join([f'the {n}' for n in locks[:4]])}.")
    if not 1 <= len(named) <= (10 if lights else 4):
        return None
    word = {"on": "on", "off": "off", "locked": "locked", "unlocked": "unlocked", "open": "open", "closed": "closed", "opening": "opening", "closing": "closing",
            "playing": "on", "paused": "paused", "idle": "idle", "standby": "off", "heat": "heating", "cool": "cooling"}

    def say(*found: Any) -> str:
        if lights:
            on = [clarify.label(s) for s, now in zip(named, found, strict=True) if isinstance(now, dict) and now.get("state") == "on"]
            return f"{_join([f'the {n}' for n in on])} {'is' if len(on) == 1 else 'are'} on.".replace("the ", "The ", 1) if on else f"All {len(named)} are off."
        parts = []
        for s, now in zip(named, found, strict=True):
            state = str((now or {}).get("state") or "") if isinstance(now, dict) else ""
            if s["entity_id"].startswith("binary_sensor."):
                state = {"on": "open", "off": "closed"}.get(state, state)
            if state not in word:
                if state in ("unavailable", "unknown"):
                    parts.append(f"the {clarify.label(s)} isn't responding, so I can't tell")
                    continue
                raise _Miss
            parts.append(f"the {clarify.label(s)} {clarify.is_are(clarify.label(s))} {word[state]}")
        text = _join(parts)
        return text[0].upper() + text[1:] + "."

    return Instant([("home_assistant_get_state", {"entity_id": s["entity_id"]}) for s in named], say)


def _people(found: Any) -> dict[str, str]:
    return {str(e.get("name") or e.get("entity_id")): str(e.get("state") or "") for e in _rows(found)}


def _who(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        people = _people(found)
        if not people or all(s in ("unknown", "unavailable", "") for s in people.values()):
            raise _Miss
        home = [n for n, s in people.items() if s == "home"]
        out = [n for n, s in people.items() if s != "home" and s not in ("unknown", "unavailable", "")]
        if not home:
            return "Nobody's home."
        return f"{_join(home)} {'is' if len(home) == 1 else 'are'} home" + (f"; {_join(out)} {'is' if len(out) == 1 else 'are'} out." if out else ".")

    return Instant([("home_assistant_list_entities", {"domain": "person"})], say)


_SUN = _rx(r"(?:when(?:'s| is| does)|what time(?:'s| is| does)|how long (?:until|till|to|before)) (?:the )?(?:sun ?(?P<way>set|rise|sets|rises|go(?:es)? down|come(?:s)? up)|(?P<dark>it (?:get|gets) dark|dark))(?: (?:today|tonight|(?P<next>tomorrow)))?")


def _sun(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"What time is sunset?" from Home Assistant's own sun (4.93.0)."""
    rising = (m.group("way") or "").startswith(("ris", "come"))

    def say(found: Any) -> str:
        at = datetime.fromisoformat(str(found["attributes"]["next_rising" if rising else "next_setting"]).replace("Z", "+00:00"))
        now = _now(siris)
        local = at.astimezone(now.tzinfo)
        if m.group("next"):   # 4.121.0: a day either way moves it by a minute or two
            if local.date() == now.date():
                return f"Sun{'rise' if rising else 'set'} tomorrow is at about {_clock(local)}."
            return f"Sun{'rise' if rising else 'set'} is at {_clock(local)} tomorrow."
        minutes = round((at - now).total_seconds() / 60)
        away = f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} minutes"
        return f"Sun{'rise' if rising else 'set'} is at {_clock(local)}{'' if local.date() == now.date() else ' tomorrow'}, in {away}."

    return Instant([("home_assistant_get_state", {"entity_id": "sun.sun"})], say)


def _is_home(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    who = (m.group("name") or m.group("name2")).lower()
    where = m.group("name2") is not None   # 4.93.0
    if who in ("my", "this", "that", "anyone", "anybody", "everyone", "everybody", "he", "she", "it", "nobody", "someone", "the"):
        return None

    def say(found: Any) -> str:
        hits = {n: s for n, s in _people(found).items() if who in n.lower().split()}
        if len(hits) != 1:
            raise _Miss
        name, state = next(iter(hits.items()))
        if state in ("unknown", "unavailable", ""):
            raise _Miss
        if where:
            return f"{name} is home." if state == "home" else f"{name} is out." if state == "not_home" else f"{name} is at {state}."
        return f"Yes, {name} is home." if state == "home" else f"No, {name} is out." if state == "not_home" else f"No, {name} is at {state}."

    return Instant([("home_assistant_list_entities", {"domain": "person"})], say)


# ---- watching and listening ----

_PLAYING = _rx(r"what(?:'s| is)(?: currently)? playing(?: (?:right now|now|at the moment))?")
_MUSIC = _rx(r"what (?:music|song) is(?: this| playing| on)(?: (?:right now|now))?|what(?:'s| is) this song")
_PLEX = _rx(r"(?:is |what is |what's |who's |who is )?(?:any(?:one|body) )?(?:watching|playing|on|using) (?:on )?plex(?: (?:right now|now|at the moment))?|is (?:anything|something|anyone|someone) (?:playing|on|running|watching(?: something| anything)?) on plex(?: (?:right now|now|at the moment))?|what(?:'s| is) (?:being watched|playing) on plex(?: (?:right now|now))?")
_WATCHED = _rx(r"what (?:did|has|have) (?P<name>i|[a-z][a-z'\-]+)(?: (?:just|recently|last))? watch(?:ed)?(?: (?:on plex|last|recently|lately|most recently))*|what(?:'s| is| was) the last thing (?P<name2>i|[a-z][a-z'\-]+) watched(?: on plex)?")
_EPISODES = _rx(r"(?:when(?:'s| is) the next episode(?: of (?:the shows i follow|my shows))?|(?:what|which|any) (?:new )?(?:episodes|shows) (?:(?:are )?(?:on|out|coming(?: up)?)|this week|air(?:ing)?)(?: this week)?|what(?:'s| is) (?:coming up |on )?(?:on )?(?:tv|sonarr) this week|(?:are there )?any new episodes(?: (?:this week|out|tonight|coming up))?)")
_DOWNLOADS = _rx(r"what(?:'s| is| movies are| films are| shows are)(?: currently)? downloading(?: (?:right now|now))?|is anything downloading(?: (?:right now|now))?")


def _plex_line(found: Any) -> list[str]:
    lines = []
    for s in _rows(found):
        who, title = s.get("name") or s.get("user"), s.get("title")
        if not title:
            raise _Miss
        lines.append(f"{who or 'Someone'} {'has paused' if s.get('state') == 'paused' else 'is watching'} {title}")
    return lines


def _music_line(found: Any) -> list[str]:
    return [f"{t['title']}" + (f" by {t['artist']}" if t.get("artist") else "") + (f" {'on' if re.search(r'(?:speakers?|tv|television|sonos|homepod|echo|mini)$', t['where'], re.I) else 'in'} the {t['where']}" if t.get("where") else "")
            for t in _rows(found) if t.get("title")]


def _plex(siris: "SirisAI", m: re.Match[str]) -> Instant:
    tool = "tautulli_current_activity" if siris.tools.get("tautulli_current_activity") is not None else "plex_now_playing"
    return Instant([(tool, {})], lambda found: f"{_join(_plex_line(found))}." if found else "Nobody's watching Plex.")


def _music(siris: "SirisAI", m: re.Match[str]) -> Instant:
    return Instant([("music_now_playing", {})], lambda found: f"{_join(_music_line(found))}." if _music_line(found) else "No music is playing.")


def _playing(siris: "SirisAI", m: re.Match[str]) -> Instant:
    """Music or Plex? Say both, rather than guess which was meant."""
    plex = _plex(siris, m).calls[0]

    def say(music: Any, watching: Any) -> str:
        parts = [f"Music: {_join(_music_line(music))}." if music is not None and _music_line(music) else "",
                 f"Plex: {_join(_plex_line(watching))}." if watching else ""]
        if music is None and watching is None:
            raise _Miss
        return " ".join(p for p in parts if p) or "Nothing's playing."

    return Instant([("music_now_playing", {}), plex], say, optional=True)


def _watched(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    who = m.group("name") or m.group("name2")
    if who.lower() in ("he", "she", "they", "we", "you", "it", "everyone", "anyone", "people", "that", "this"):
        return None
    me = who.lower() == "i"
    today = _now(siris).date()

    def say(found: Any) -> str:
        if isinstance(found, dict):
            if found.get("error"):
                raise _Miss
            rows = _rows(found.get("history") or [])
        else:
            rows = _rows(found)
        name = "You" if me else str((rows[0].get("name") if rows else None) or who.title())
        if not rows:
            return f"{name} {'have' if me else 'has'}n't watched anything lately, as far as Plex knows."
        first = rows[0]
        if not first.get("title") or not first.get("date"):
            raise _Miss
        when = _day(datetime.fromtimestamp(int(first["date"]), clock.get_zone(siris.settings.timezone)).date(), today)
        before = list(dict.fromkeys(str(r.get("show") or r["title"]) for r in rows[1:] if r.get("title")))
        before = [b for b in before if b != str(first.get("show") or first["title"])][:3]
        return f"{name} last watched {first['title']}, {when}." + (f" Before that: {_join(before)}." if before else "")

    return Instant([("tautulli_recent_history", {"user": "me" if me else who, "length": 10})], say)


def _episodes(siris: "SirisAI", m: re.Match[str]) -> Instant:
    today = _now(siris).date()

    def say(found: Any) -> str:
        rows = sorted((r for r in _rows(found) if r.get("series_title") and r.get("air_date")), key=lambda r: str(r["air_date"]))
        if not rows:
            return "No new episodes in the next week."
        return _some(list(dict.fromkeys(f"{r['series_title']} {_day(date.fromisoformat(str(r['air_date'])[:10]), today)}" for r in rows)), 6) + "."   # a whole season comes out in one day

    return Instant([("sonarr_calendar", {"days_ahead": 7})], say)


_COMING = _rx(r"what(?:'s| is|'s new and| new things are| films and shows are|(?: new)? (?:films|movies) are) (?:coming out|out|being released|releasing)(?: (?:this|in the next|over the next) week)")


def _coming(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"What's coming out this week?" (4.137.3): the shows and films Sonarr and Radarr follow, by the day where you live."""
    today, zone = _now(siris).date(), clock.get_zone(siris.settings.timezone)
    films_only = bool(re.search(r"\b(?:films|movies) are\b", m.group(0), re.I)) and "shows" not in m.group(0).lower()

    def on(stamp: Any) -> date | None:
        try:
            at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            return None
        return at.astimezone(zone).date() if at.tzinfo and (at.hour or at.minute) else at.date()

    def say(*found: Any) -> str:
        shows, films = [], []
        for r in (r for f in found if f is not None for r in _rows(f)):
            if r.get("series_title"):
                if (day := on(r.get("air_date"))) and today <= day <= today + timedelta(days=7):
                    shows.append((day, f"{r['series_title']} {_day(day, today)}"))
            elif r.get("title"):
                near = sorted((d, w) for k, w in (("in_cinemas", "in cinemas"), ("digital_release", "to watch at home"), ("physical_release", "on disc")) if (d := on(r.get(k))) and today <= d <= today + timedelta(days=7))
                if near:
                    films.append((near[0][0], f"{r['title']} {near[0][1]} {_day(near[0][0], today)}"))
        parts = [f"{what}: {_some(list(dict.fromkeys(t for _, t in sorted(rows))), 6)}." for what, rows in (("Shows", shows), ("Films", films)) if rows]
        return " ".join(parts) or f"Nothing {'' if films_only else 'you follow '}is out in the next week."

    calls: list[tuple[str, dict[str, Any]]] = [*([] if films_only else [("sonarr_calendar", {"days_ahead": 7})]), ("radarr_calendar", {"days_ahead": 7})]
    calls = [c for c in calls if siris.tools.get(c[0]) is not None]
    return Instant(calls, say, optional=len(calls) > 1) if calls else None


def _downloads(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(films: Any, shows: Any) -> str:
        if films is None and shows is None:
            raise _Miss
        from app.cortex.screens import loads

        names = [r["called"] for r in loads([r for part in (films, shows) if part is not None for r in _rows(part)])]
        return f"{_count(len(names), 'download')}: {_some(names)}." if names else "Nothing's downloading."

    return Instant([("radarr_queue", {}), ("sonarr_queue", {})], say, optional=True)


# ---- life admin ----

_EMAIL = _rx(r"(?:do i have|have i got|are there|is there)?(?: )?any (?:new |unread |important )*(?:emails?|mail)(?: today)?|what(?:'s| is) in my (?:inbox|emails?)|how many (?:unread |new )*emails (?:do i have|have i got)|check my emails?")
_REMINDERS = _rx(r"(?:what|which) reminders (?:do i have|have i got|are set|are coming up|are there)(?: (?:for )?(?P<when>today|tonight|tomorrow|this week|this weekend|(?:on )?\w+day))?|what am i being reminded (?:about|of)(?: (?P<when2>today|tonight|tomorrow|this week|this weekend|(?:on )?\w+day))?|(?:do i have|have i got) any reminders (?:for )?(?P<when3>today|tonight|tomorrow|this week|this weekend|(?:on )?\w+day)|(?:list|show me|what are) my reminders|(?:do i have|have i got) any reminders(?: set)?|(?:what|which) (?P<only>alarms|timers) (?:do i have|have i got|are (?:set|running|on|going))|(?:are there |do i have |have i got )?any (?P<only2>alarms|timers)(?: (?:set|running|on|going))?")
_BILLS = _rx(r"(?:what|which) bills(?: are| do i have)?(?: due)?(?: (?:soon|coming up|this week|this month))?|(?:do i have |are there |have i got )?any bills(?: due| coming up)?(?: soon)?|what(?:'s| is) due(?: soon| this week| this month)?")
_PARCELS = _rx(r"(?:(?:are|is)(?: there)? )?any (?:parcels?|packages?|deliver(?:y|ies))(?: (?:on the way|coming|due|arriving))?(?: today| soon)?|where(?:'s| is| are) my (?:parcels?|packages?|deliver(?:y|ies))|(?:do i have|have i got) any (?:parcels|packages|deliveries)(?: (?:coming|on the way))?|what (?:parcels|deliveries) are (?:coming|on the way)")


def _email(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        rows = _rows(found)
        important = [r for r in rows if r.get("important")]
        if not rows:
            return "No unread emails from the last few days."
        named = [f"{re.sub(r' *<[^>]*>', '', str(r.get('from') or 'someone')).strip(' \"') or r.get('from')} about {str(r.get('subject') or 'nothing in particular').strip()}" for r in important]
        text = f"{_count(len(rows), 'unread email')}, " + (f"{len(important)} important" if important else "none of them important")
        return f"{text}: {_some(named, 3)}.".replace("?.", "?") if named else f"{text}."

    return Instant([("email_list_unread", {})], say)


_WAITING = _rx(r"who (?:hasn't|has not|still hasn't|didn't|is yet to) (?:replied|reply|answered|answer|got(?:ten)? back|get back|responded|respond)(?: to)?(?: me| my emails?)?(?: yet)?|"
               r"(?:who|what)(?: else)? am i (?:still )?waiting (?:on|for)(?: (?:a reply|an answer|to hear back)(?: from)?)?|(?:am i|are we) waiting on any(?:one|body|thing)")
_OWED = _rx(r"who (?:do i|have i|should i)(?: still)? (?:need to|have to|got to|to|yet to)?(?: )?(?:reply|answer|get back|write back|respond|email back)(?: to)?|(?:what|which) emails? (?:do i (?:still )?(?:need|have) to|should i|haven't i|have i not)(?: yet)? (?:reply|replied|answer|answered|respond|responded)(?: to)?(?: yet)?|"
            r"(?:who|what|which emails?) (?:haven't i|have i not|have i forgotten to|did i forget to) (?:replied|reply|answered|answer|got(?:ten)? back|get back)(?: to)?(?: yet)?|(?:do i|have i got) (?:need to reply to |any emails to (?:answer|reply to))(?:anyone|anybody)?")
_HEARD = _rx(r"(?:have i heard(?: back)? from|did i (?:hear(?: back)?|get (?:anything|an email|a reply|any emails?)) from) (?P<from>[\w .'-]+?)(?: yet)?|(?:(?:are there |have i (?:got|had) |do i have )?any (?:new )?emails? from) (?P<from2>[\w .'-]+?)|(?:did|has) (?P<who>[\w .'-]+?)(?P<did> (?:reply|replied|email(?:ed)?|answer(?:ed)?|respond(?:ed)?|write back|written back|get back|got(?:ten)? back)(?: (?:to )?me| to my email)?(?: back)?)(?: yet)?")
_FIND_MAIL = _rx(r"(?:find|show me|look for|search(?: my emails?)? for|(?:do i have|is there|have i got))(?: me)? (?:the |an? |any |my |that )?(?:last |latest )?(?:emails?|mail)(?: (?:from|with) (?P<who>[\w .'-]+?))?(?: (?:about|with|mentioning|that (?:says|mentions)|on) (?P<words>[\w .'&-]+?))?")


def _person(row: dict[str, Any], key: str = "from") -> str:
    from email.utils import parseaddr

    name, address = parseaddr(str(row.get(key) or ""))
    return name.strip(" '\"") or address or "someone"


def _sent_when(siris: "SirisAI", text: str) -> str:
    from app.email.client import when_sent

    at = when_sent(text)
    if not at:
        return ""
    local = datetime.fromtimestamp(at, clock.get_zone(siris.settings.timezone))
    today = _now(siris).date()
    return f" {_day(local.date(), today)}" + (f" at {_clock(local)}" if (today - local.date()).days < 2 else "")


def _waiting(siris: "SirisAI", m: re.Match[str], key: str) -> Instant:
    def say(found: Any) -> str:
        rows = found[key]
        if not rows:
            return "Nobody: every email you asked something in has had a reply." if key == "waiting_on" else "Nobody: there's no email with a question for you that's still waiting."
        said = [f"{r['who']} about {r['subject']}, {_count(r['days'], 'day')}" for r in rows]
        lead = "hasn't replied" if len(rows) == 1 else "haven't replied"
        return (f"{_count(len(rows), 'person', 'people')} {lead}: " if key == "waiting_on" else f"{_count(len(rows), 'email')} to answer: ") + "; ".join(said[:5]) + (f"; and {len(said) - 5} more" if len(said) > 5 else "") + "."

    return Instant([("email_waiting", {})], say)


def _heard(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Has Sam replied?", "have I heard from Sam?"."""
    who = re.sub(r"^(?:the|my) (?=bank$|council$|school$|insurance$|landlord$|agent$|accountant$)", "", (m.group("who") or m.group("from") or m.group("from2")).strip(), flags=re.I)   # 4.109.0
    if re.match(r"(?:any(?:one|body)|everyone|he|she|they|it|you|i|we|the|my|a)\b", who, re.I) or len(who.split()) > 3:   # "the builder" is no name to look for
        return None

    def say(found: Any) -> str:
        rows = [r for r in _rows(found) if not r.get("sent_by_you")]
        if not rows:
            return f"No, nothing from {who.title() if who.islower() else who} in the last month."
        names = {_person(r) for r in rows}
        if len(names) > 1:
            return f"Yes: {_some([f'{_person(r)}{_sent_when(siris, r["date"])} about {r["subject"] or "nothing in particular"}' for r in rows], 3)}."
        return f"Yes, {_person(rows[0])} emailed{_sent_when(siris, rows[0]['date'])}: {rows[0]['subject'] or 'no subject'}."

    return Instant([("email_search", {"who": who, "sent": False, "since_days": 30})], say)


def _find_mail(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    arguments = {k: v.strip() for k in ("who", "words") if (v := m.group(k))}
    if not arguments:
        return None

    def say(found: Any) -> str:
        rows = _rows(found)
        if not rows:
            return "I can't find one" + (f" with {arguments['who']}" if "who" in arguments else "") + (f" about {arguments['words']}" if "words" in arguments else "") + "."
        said = [f"{'you to ' + _person(r, 'to') if r.get('sent_by_you') else _person(r)}{_sent_when(siris, r['date'])}: {r['subject'] or 'no subject'}" for r in rows]
        return f"{'The latest is ' if len(rows) > 1 else 'Found it: '}{said[0]}." + (f" Also {'; '.join(said[1:3])}." if len(rows) > 1 else "")

    return Instant([("email_search", arguments)], say)


def _reminders(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import dated, jot

    today = _now(siris).date()
    only = (m.group("only") or m.group("only2") or "").lower()   # 4.91.0: "what alarms do I have"

    asked = next((m.group(g) for g in ("when", "when2", "when3") if m.groupdict().get(g)), "")
    try:
        span = _span(siris, asked) if asked else None
    except ValueError:   # "someday"
        return None

    def say(found: Any) -> str:
        parts = []
        if only == "timers":
            return _left(siris, _rows(found))
        for r in _rows(found):
            text = str(r.get("message") or r.get("text") or "").rstrip(".")
            if only and text not in dated.ALARMS:
                continue
            if not text or not r.get("due_at"):
                raise _Miss
            if not only and jot._is_timer(r):  # noqa: SLF001 - said below, as what's left
                continue
            at = datetime.fromisoformat(str(r["due_at"]).replace("Z", "+00:00"))
            at = (at if at.tzinfo else at.replace(tzinfo=ZoneInfo("UTC"))).astimezone(clock.get_zone(siris.settings.timezone))
            if span is not None and not span[0] <= at.date() <= span[1]:
                continue
            again = f", {r['repeats']}" if r.get("repeats") else ""
            parts.append(f"{text}, {'' if span is not None and span[0] == span[1] else _day(at.date(), today) + ' '}at {_clock(at)}{again}")
        if span is not None:
            return f"{_count(len(parts), 'reminder')} {span[2]}: {'; '.join(parts[:6])}{f'; and {len(parts) - 6} more' if len(parts) > 6 else ''}." if parts else f"No reminders {span[2]}."
        if only:
            return f"{_count(len(parts), 'alarm')}: {'; '.join(p.split(', ', 1)[1] for p in parts[:6])}." if parts else "No alarms set here. I can't see the ones in your phone's clock."
        return (f"{_count(len(parts), 'reminder')}: {'; '.join(parts[:6])}{f'; and {len(parts) - 6} more' if len(parts) > 6 else ''}." if parts else "No reminders set.") + (f" {_left(siris, _rows(found))}" if any(jot._is_timer(r) for r in _rows(found)) else "")  # noqa: SLF001

    return Instant([("list_reminders", {"only_here": True} if only else {})], say)


def _bills(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        parts = []
        for b in _rows(found):
            if not (b.get("service") or b.get("label")):
                raise _Miss
            parts.append(str(b.get("label") or b["service"]))   # "Netflix renews Mon 5 Jan for $25.99"
        return f"{_some(parts, 6)}." if parts else "No bills coming up that I know of."

    return Instant([("bills_upcoming", {})], say)


def _parcels(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        parts = [f"{p['label']} ({p.get('status_text') or p.get('status') or 'no news yet'}{f', due {p['eta']}' if p.get('eta') else ''})" for p in _rows(found) if p.get("label")]
        return f"{_count(len(parts), 'parcel')}: {_some(parts)}." if parts else "No parcels being tracked."

    return Instant([("parcel_list", {})], say)


# ---- you ----

_SLEEP = _rx(r"how (?:did|well did) i sleep(?: last night)?|how was my sleep(?: last night)?|how (?:much|long) (?:sleep did i get|did i sleep)(?: last night)?")
_READY = _rx(r"what(?:'s| is) my readiness(?: (?:today|score|this morning|score today))?|how(?:'s| is) my readiness(?: (?:today|score|this morning|looking))?|how (?:ready|recovered) am i(?: today)?|am i (?:well |fully )?recovered(?: (?:today|yet))?|how(?:'s| is) my recovery(?: (?:today|looking))?")


def _health(siris: "SirisAI", m: re.Match[str], sleep: bool) -> Instant:
    def say(found: Any) -> str:
        if not isinstance(found, dict):
            raise _Miss
        if sleep:
            s = found.get("sleep") or {}
            hours = (s.get("last_night") or {}).get("hours")
            if not hours:
                return "Last night's sleep hasn't come through yet."
            minutes = round(hours * 60)
            text = f"You slept {minutes // 60} h {minutes % 60} min"
            text += f", a sleep score of {s['score']}" + (f" ({str(s['band']).lower()})" if s.get("band") else "") if s.get("score") is not None else ""
            return text + "." + (f" {s['advice']}" if s.get("advice") else "")
        r = found.get("readiness")
        if not isinstance(r, dict) or r.get("score") is None:
            return "Today's readiness isn't in yet."
        from app.health.overview import spoken_label

        return f"Your readiness is {r['score']}" + (f", {str(r['band']).lower()}" if r.get("band") else "") + "." + spoken_label(r) + (f" {r['advice']}" if r.get("advice") else "")

    return Instant([("health_overview", {})], say)


# ---- the servers ----

_SERVER = _rx(r"is (?:the |my )?(?:home )?server (?:healthy|ok|okay|fine|up|all right|alright)|how(?:'s| is) (?:the |my )?(?:home )?server(?: (?:doing|going))?")
_UPDATES = _rx(r"(?:which|what|are there any|do any|any)(?: docker)? (?:containers? (?:have |need |has )?updates?(?: available| waiting)?|updates (?:to install|available|waiting)|container updates?(?: available| waiting)?)(?: are (?:available|waiting))?")


def _server(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        system = found.get("system") if isinstance(found, dict) else None
        if not isinstance(system, dict) or not isinstance(system.get("disk"), dict):
            raise _Miss
        full = [(path, d.get("percent_used")) for path, d in system["disk"].items() if isinstance(d, dict) and d.get("percent_used") is not None]
        memory = (system.get("memory") or {}).get("percent_used")
        boxes = found.get("docker_containers")
        boxes = boxes if isinstance(boxes, list) else []
        down = [str((c.get("names") or [c.get("id")])[0]) for c in boxes if isinstance(c, dict) and
                (c.get("state") in ("exited", "dead", "restarting") or "unhealthy" in str(c.get("status") or ""))]
        wrong = [f"{_some(down)} {'isn\'t' if len(down) == 1 else 'aren\'t'} running properly"] if down else []
        wrong += [f"{path} is {pct:g}% full" for path, pct in full if pct >= 90]
        wrong += [f"memory is {memory:g}% used"] if memory is not None and memory >= 92 else []
        if wrong:
            return f"Not quite: {_join(wrong)}."
        worst = max(full, key=lambda f: f[1], default=None)
        extra = [f"{_count(len(boxes), 'container')} fine" if boxes else "", f"processor at {system['cpu_percent']:g}%" if system.get("cpu_percent") is not None else "",
                 f"memory {memory:g}% used" if memory is not None else "", f"fullest disk {worst[1]:g}%" if worst else ""]
        return f"Yes, it's healthy: {_join(extra)}."

    return Instant([("server_health_check", {})], say)


def _updates(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(found: Any) -> str:
        if not isinstance(found, dict) or not isinstance(found.get("updates"), list):
            raise _Miss
        names = [str(u.get("container")) for u in _rows(found["updates"]) if u.get("container")]
        return f"{_count(len(names), 'container has an update', 'containers have updates')}: {_some(names, 8)}." if names else "Every container is up to date."

    return Instant([("docker_check_updates", {})], say)


# ---- the time ----

_TIME = _rx(r"what(?:'s| is) the time(?: (?:right now|now))?(?: in (?P<city>[a-z][a-z .\-]+?))?|what time is it(?: (?:right now|now))?(?: in (?P<city2>[a-z][a-z .\-]+?))?")
_CLOCK_SAID = r"\d{1,2}(?:[:.][0-5]\d)? ?(?:[ap]\.?m\.?)?|midday|noon|midnight"
_TIME_WHEN = _rx(rf"(?:what time (?:is|will) it(?: be)?|what(?:'s| is|'ll| will)(?: be)? the time)(?: here| in (?P<city>[a-z][a-z .\-]+?)) (?:when|if) it(?:'s| is) (?P<at>{_CLOCK_SAID})(?: (?:here|in (?P<city2>[a-z][a-z .\-]+?)))?|(?:what(?:'s| is)|when(?:'s| is)) (?P<at3>{_CLOCK_SAID}) (?P<city3>[a-z][a-z .\-]+?) time(?: (?:here|for me|in my time|our time))?")
_DATE = _rx(r"what(?:'s| is)(?: the| today's) (?:date|day)(?: today)?|what day(?: of the week)? is it(?: today)?")


def _time(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    city = (m.group("city") or m.group("city2") or "").strip().lower()
    if not city:
        return Instant([], lambda: f"It's {_clock(_now(siris))}.")
    zones = [z for z in sorted(available_timezones()) if "/" in z and not z.startswith("Etc/") and z.rsplit("/", 1)[-1].replace("_", " ").lower() == city]
    if not zones:
        return None
    there = _now(siris).astimezone(ZoneInfo(zones[0]))
    return Instant([], lambda: f"It's {_clock(there)} {_day(there.date(), _now(siris).date())} in {city.title()}.")


def _zone_of(city: str) -> str | None:
    city = city.strip().lower()
    return next((z for z in sorted(available_timezones()) if "/" in z and not z.startswith("Etc/") and z.rsplit("/", 1)[-1].replace("_", " ").lower() == city), None)


def _time_when(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"What time is it in London when it's 9 am here?" and "what's 3 pm London time?" (4.136.0)."""
    now, back = _now(siris), m.group("city3")
    other = m.group("city2") or back
    said, zones = (m.group("at") or m.group("at3")).lower(), [_zone_of(c) if c else None for c in (other, m.group("city"))]
    if (other and zones[0] is None) or (m.group("city") and zones[1] is None):
        return None
    t = re.match(r"(\d{1,2})(?:[:.](\d\d))? ?([ap])?", said)
    if t is None:
        hour, minute = 0 if said == "midnight" else 12, 0
    else:
        hour, minute = int(t.group(1)), int(t.group(2) or 0)
        if hour > 23 or t.group(3) and not 1 <= hour <= 12 or not t.group(3) and 1 <= hour <= 12:   # "when it's 9": morning or night?
            return None
        hour = hour % 12 + (12 if t.group(3) == "p" else 0) if t.group(3) else hour
    there = now.astimezone(ZoneInfo(zones[0])) if zones[0] else now
    at = there.replace(hour=hour, minute=minute, second=0, microsecond=0)
    out = at.astimezone(ZoneInfo(zones[1]) if zones[1] else now.tzinfo)
    gap = (out.date() - at.date()).days
    day = {0: "", 1: " the next day", -1: " the day before"}.get(gap, "")
    if zones[0] == zones[1]:   # "here when it's 5 pm here"
        return None
    name = (m.group("city") or "").strip().title()
    return Instant([], lambda: f"It's {_clock(out)}{day}{f' in {name}' if name else ' here'}.")


def _date(siris: "SirisAI", m: re.Match[str]) -> Instant:
    now = _now(siris)
    return Instant([], lambda: f"It's {now:%A}, {now.day} {now:%B %Y}.")


# ---- 4.87.0: more of what gets asked ----

_NEXT = _rx(r"(?:when|what)(?:'s| is) (?:my |the )?next (?:appointment|meeting|event|thing(?: on my calendar| on)?)|what(?:'s| is) (?:next|coming up) (?:in|on) my calendar")
_HOT = _rx(rf"how (?:hot|cold|warm) (?:will|is) it (?:get|be|going to (?:get|be))(?: {_WHEN})?|what(?:'s| is) the (?:high|top|maximum)(?: temperature)? {_WHEN.replace('<when>', '<when2>')}")
_JACKET = _rx(r"(?:do|will|should) i (?:need|take|wear|bring) (?:a |my )?(?:jacket|coat|jumper)(?: today| tonight)?")
_ON_LIST = _rx(r"(?:what(?:'s| is)|show me|read(?: me)?|what do (?:i|we) have)(?: (?:on|what's on))? (?:the |my |our )(?:(?P<name>[\w' \-]+?) )?list|what do (?:i|we) need (?:from|at) the (?P<shop>shops?|supermarket)|(?:i'm|we're|i am|we are) (?:now )?(?:at|in) the (?P<shop2>shops?|supermarket)(?: now)?")
_TIMER_LEFT = _rx(r"how (?:long|much time)(?:'s| is| has| have)?(?: i got)?(?: left| to go)(?: (?:on|for) (?:the |my )?(?P<what>.+?)(?: timers?)?)?|(?:cancel|stop) (?:the|my) timer")
_INSIDE = _rx(r"(?:what(?:'s| is) the temperature|how (?:hot|cold|warm) is it) (?:inside|indoors|in (?:here|the house)|in (?:the |my )?(?P<room>[\w' ]+?))(?: (?:right now|now))?")
_SET_TO = _rx(r"what(?:'s| is) (?:the |my )?(?P<name>[\w' ]*?(?:heater|heating|thermostat|aircon|air con|ac)) (?:set to|on)")


def _next(siris: "SirisAI", m: re.Match[str]) -> Instant:
    now = _now(siris)

    def say(found: Any) -> str:
        ahead = []
        for e in _rows(found):
            if e.get("start"):
                on, at = _at(siris, str(e["start"]))
                if at is not None and at.tzinfo is not None and at > now:   # an all-day event isn't an appointment
                    ahead.append((at, on, str(e.get("summary") or "something without a title").strip()))
        if not ahead:
            return f"Nothing with a time in your calendar for the next two weeks.{_unread(siris)}"
        at, on, title = min(ahead)
        return f"{title}, {_day(on, now.date())} at {_clock(at)}.{_unread(siris)}"

    return Instant([("calendar_upcoming_events", {"days_ahead": 14})], say)


_FREE = _rx(r"(?:am i|are we) (?P<how>free|available|busy)(?: for (?:lunch|dinner|a (?:call|meeting|coffee|drink)))? (?P<rest>[\w:. ']+?)")
_WHEN_IS = _rx(r"(?:(?:when|what (?:time|day))(?:'s| is|'re| are)|how long (?:until|till|to|before)) (?:my |the |our )?(?P<name>[\w' &-]+?)(?: again)?")
_PARTS = {"morning": (6, 12), "afternoon": (12, 17), "evening": (17, 23), "night": (17, 23)}


def _free(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Am I free on Thursday afternoon?" (4.91.0)."""
    from app.cortex import dated

    now, taken = _now(siris), dated.take(m.group("rest"))
    if taken is None or taken.rest or set(taken.got) - {"day", "time", "part"} or not taken.got:
        return None
    got = taken.got
    days = dated._dates(got.get("day"), now)  # noqa: SLF001
    if days is None or len(days) > 1 and "next" in got["day"].split():
        return None
    day, zone, tonight = (days or [now.date()])[0], clock.get_zone(siris.settings.timezone), got.get("day") == "tonight"
    part = "evening" if tonight else next((p for p in _PARTS if p in got.get("part", "")), None)
    if "time" in got:
        hours = dated._hours(got, False)  # noqa: SLF001
        if hours is None:
            return None
        start = datetime(day.year, day.month, day.day, hours[0][-1], hours[1], tzinfo=zone)   # "at 6": the evening
        end, when = start + timedelta(hours=1), f"{_day(day, now.date())} at {_clock(start)}"
    else:
        first, last = _PARTS[part] if part else (7, 23)
        start, end = (datetime(day.year, day.month, day.day, h, tzinfo=zone) for h in (first, last))
        when = "tonight" if tonight else _day(day, now.date()) if not part else f"this {part}" if day == now.date() else f"{_day(day, now.date())} {part}"
    if end <= now:
        return None
    start = max(start, now.replace(second=0, microsecond=0))
    busy = m.group("how").lower() == "busy"

    def say(found: Any) -> str:
        timed, whole = [], []
        for e in _rows(found):
            title = str(e.get("summary") or "something without a title").strip()
            at = _at(siris, str(e["start"]))[1] if e.get("start") else None
            until = _at(siris, str(e["end"]))[1] if e.get("end") else None
            if at is None:
                whole.append(title)
            else:
                timed.append(f"{title}, {_clock(at)}{f' to {_clock(until)}' if until and until != at else ''}")
        also = f" All day: {_some(whole)}." if whole else ""
        if not timed:
            return f"{'No, nothing on' if busy else 'Yes, free'} {when}.{also}{_unread(siris)}"
        return f"{'Yes' if busy else 'No' if 'time' in got else 'Not all of it'}. {when[0].upper()}{when[1:]}: {'; '.join(timed[:6])}.{also}{_unread(siris)}"

    return Instant([("calendar_check_conflicts", {"start": start.isoformat(), "end": end.isoformat()})], say)


_WEEK = _rx(r"(?:what(?:'s| is| does)|how(?:'s| is| does)|show me|tell me about|help me plan|plan|run me through|give me) (?:my |the |our )?(?P<next>next )?week(?: ahead)?(?: (?:look(?:ing|s)?|shaping up)(?: like)?| like)?(?: for)?(?: me)?|"
            r"what(?:'s| is| do i have| have i got)(?: on| happening)?(?: in my calendar)?(?: for)? (?P<next2>next) week|what(?:'s| is) (?:my|the) week ahead")
_FIT = _rx(rf"(?:when (?:can|could|do|would) i (?:have|fit in|fit|get|find|spare)|when (?:do i have|have i got)|find(?: me)?|when am i(?: next)? free for|do i have) (?P<len>{r'(?:[0-9]{1,3}|an?(?: free| spare)?|half an|one|two|three|four)(?: and a half)? ?-?(?:minutes?|mins?|hours?|hrs?)'})(?: (?:free|spare|gap|slot|window))?(?: (?P<when>today|tomorrow|this week|next week|on \w+day|this \w+day))?(?: in the (?P<part>morning|afternoon|evening))?")


_FREE_WHEN = _rx(rf"(?:when|what time)(?:'s| is| am| are)? (?:i|we|am i|are we) free (?P<when>{_WHEN.replace('?P<when>', '?:')})|(?:when|what time) (?:am i|are we) (?:next )?free|how (?:busy|free) (?:am i|is my day|are we) (?P<when2>{_WHEN.replace('?P<when>', '?:')})")


def _free_when(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"When am I free tomorrow?" (4.103.0): the gaps of half an hour or more, in waking hours."""
    now = _now(siris)
    first, last, said = _span(siris, m.group("when") or m.group("when2") or "today")
    if first != last:
        return None
    start, end = (datetime(first.year, first.month, first.day, h, tzinfo=now.tzinfo) for h in ((17, 22) if said == "tonight" else (8, 21)))
    if first == now.date():
        start = max(start, now.replace(second=0, microsecond=0))
    if end - start < timedelta(minutes=30):
        return None

    def say(found: Any) -> str:
        busy, whole = [], []
        for e in _rows(found):
            at, until = (_at(siris, str(e[k]))[1] if e.get(k) else None for k in ("start", "end"))
            if at is None:
                whole.append(str(e.get("summary") or "something without a title").strip())
            else:
                busy.append((at, until or at + timedelta(hours=1)))
        also = (f" All day: {_some(whole)}." if whole else "") + _unread(siris)
        gaps, at = [], start
        for a, b in sorted(busy):
            if a - at >= timedelta(minutes=30):
                gaps.append((at, a))
            at = max(at, b)
        if end - at >= timedelta(minutes=30):
            gaps.append((at, end))
        if not busy:
            return f"Nothing in your calendar {said}, so whenever you like.{also}"
        if not gaps:
            return f"You're booked up {said}.{also}"
        spans = [f"from {_clock(a)} on" if b == end else f"until {_clock(b)}" if a == start else f"{_clock(a)} to {_clock(b)}" for a, b in gaps]
        return f"{said[0].upper()}{said[1:]} you're free {_join(spans)}.{also}"

    return Instant([("calendar_check_conflicts", {"start": start.isoformat(), "end": end.isoformat()})], say)


_LOOKING = _rx(r"(?:what are you|are you still|are you) (?:looking into|researching)(?: (?:anything|that|it))?(?: (?:right )?now)?|what did you find(?: out)?(?: (?:about|on) (?P<about>[\w .'&-]+?))?|(?:did you|have you) (?:find|found) (?:anything|out|anything out)(?: (?:about|on) (?P<about2>[\w .'&-]+?))?(?: yet)?")


def _looking(siris: "SirisAI", m: re.Match[str]) -> Instant:
    about = set(re.findall(r"\w+", (m.group("about") or m.group("about2") or "").lower())) - {"the", "a", "an", "my"}

    def say(found: Any) -> str:
        def fits(e: dict[str, Any]) -> bool:
            return about <= set(re.findall(r"\w+", e["what"].lower()))
        waiting, done = [e for e in found["looking_into"] if fits(e)], [e for e in found["found_out"] if fits(e)]
        if waiting:
            return f"I'm still looking into {_some([e['what'] for e in waiting])}. I'll tell you when I have an answer."
        if done and " find" in f" {m.group(0).lower()}".replace("found", "find"):
            return f"On {done[0]['what']}: {done[0]['answer']}"
        if about:
            raise _Miss
        return "I'm not looking into anything at the moment."

    return Instant([("errands", {})], say)


def _week(siris: "SirisAI", m: re.Match[str]) -> Instant:
    return Instant([("week_ahead", {"next_week": True} if m.group("next") or m.group("next2") else {})], lambda found: str(found["text"]))


def _fit(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import diary

    asked = diary.gap(siris, m.group("len"), m.group("when"), m.group("part"), _now(siris))
    if asked is None:
        return None

    def say(found: Any) -> str:
        rows = _rows(found)
        if not rows:
            return f"I can't find a gap that long.{_unread(siris)}"
        return f"You're free {_join([r['said'] for r in rows], 'or')}.{_unread(siris)}"

    return Instant([("calendar_find_free_time", asked)], say)


def _been(siris: "SirisAI", name: str) -> list[str]:
    """What was on earlier today by that name (4.121.0): the search only looks ahead."""
    from app.plugins.builtin.calendar import named

    now = _now(siris)
    rows = named(siris.calendar.events_between(now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC), now.astimezone(UTC)), name) if getattr(siris, "calendar", None) is not None else []   # type: ignore[union-attr]
    return [f"{r['summary']} was today at {_clock(at)}" for r in rows for _, at in [_at(siris, str(r["start"]))] if at is not None]


_WITH = _rx(r"who am i (?:having |getting |going to |doing |at )?(?P<name>(?:the |my )?[\w' ]+?) with(?: (?:today|tomorrow|this week))?|who(?:'s| is) (?:at |coming to |in |going to )(?:the |my )(?P<name2>[\w' ]+?)")


def _with_whom(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Who am I having lunch with?" (4.137.0): whoever the event names, in its title or its guests."""
    name = re.sub(r"^(?:the|my) ", "", m.group("name") or m.group("name2"), flags=re.I)

    def say(found: Any) -> str:
        today = _now(siris).date()
        for r in _rows(found):
            title, on = str(r["summary"]), _at(siris, str(r["start"]))[0]
            guests = [g for g in (str(a.get("name") or a.get("email") or "") if isinstance(a, dict) else str(a) for a in r.get("attendees") or []) if g]
            who = _join(guests[:5]) if guests else (w[1] if (w := re.search(r"\bwith (.+)$", title, re.I)) else "")
            if who:
                return f"{who}, {_day(on, today)}."
        raise _Miss

    return Instant([("calendar_find_event", {"name": name})], say)


def _when_is(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"When's my dentist appointment?" (4.91.0). With nothing of that name it's the model's: it may be in an email."""
    from app.plugins.builtin.calendar import _GENERIC

    if not set(re.findall(r"[\w']+", m.group("name").lower())) - _GENERIC:
        return None

    def say(found: Any) -> str:
        today, parts, seen = _now(siris).date(), [], set()
        for r in _rows(found):
            title = str(r["summary"])
            if title.lower() in seen:
                continue
            seen.add(title.lower())
            on, at = _at(siris, str(r["start"]))
            gap = (on - today).days
            parts.append(f"{title} is {_day(on, today)}{f' at {_clock(at)}' if at else ''}{f', in {gap} days' if gap > 1 else ''}")
        if not parts:
            parts = _been(siris, m.group("name"))
        if not parts:
            raise _Miss
        return f"{'; '.join(parts[:3])}."

    return Instant([("calendar_find_event", {"name": m.group("name")})], say)


_WEAR = _rx(r"what should i wear(?: today)?|what(?:'s| is) (?:it like|the weather like) to wear|how should i dress(?: today)?")


def _jacket(siris: "SirisAI", m: re.Match[str]) -> Instant:
    today = _now(siris).date().isoformat()
    wear = "jacket" not in m.group(0).lower() and _WEAR.match(m.group(0)) is not None

    def say(found: Any) -> str:
        d = next(d for d in [*_rows(found), {}] if not d or d.get("date") == today)
        if d.get("high_c") is None:
            raise _Miss
        high, low, chance = round(d["high_c"]), d.get("low_c"), d.get("rain_chance_percent") or 0
        why = f"a high of {high} °C" + (f" and a low of {round(low)}" if low is not None else "") + (f", {chance}% chance of rain" if chance >= 30 else "")
        if wear:
            what = "Something light" if high >= 27 else "Short sleeves" if high >= 21 else "Long sleeves" if high >= 16 else "Something warm"
            also = [w for w, yes in (("a jacket for later", high >= 16 and low is not None and low < 13), ("a coat that takes the rain" if high < 16 else "an umbrella", chance >= 50)) if yes]
            return f"{what}{', with ' + _join(also) if also else ''}: {why} today."
        need = "Yes" if high < 18 or chance >= 60 else "Maybe for later" if low is not None and low < 13 else "Probably not"
        return f"{need}: {why} today."

    return Instant([("weather_forecast", {"days": 1})], say)


def _on_list(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import jot

    where = jot.the_list(siris, "shopping" if m.group("shop") or m.group("shop2") else m.group("name"))
    if where is None:
        return None

    def say(found: Any) -> str:
        rows = _rows(found)
        if len(rows) != 1 or rows[0].get("error"):
            raise _Miss
        names = [str(i.get("summary") or i.get("item") or "") if isinstance(i, dict) else str(i) for i in rows[0].get("items") or []]
        names = [n for n in names if n]
        return f"{len(names)} on {where[1]}: {_some(names, 12)}." if names else f"Nothing on {where[1]}."

    return Instant([("home_assistant_get_todo_items", {"list_name": where[0]})], say)


def _left(siris: "SirisAI", rows: list[dict[str, Any]], what: str = "") -> str:
    """What's left on the timers, and the ones on hold (4.106.0)."""
    from app.cortex import jot
    from app.reminders import paused

    what = re.sub(r"\b(?:the|my|timers?)\b", "", what, flags=re.I).strip()
    held = paused.said(siris, what)
    if held and not any(jot._is_timer(r) for r in (jot._named(rows, what) if what else rows)):  # noqa: SLF001
        return held
    return " ".join(p for p in (jot.timers_left(rows, what), held) if p)


def _timer_left(siris: "SirisAI", m: re.Match[str]) -> Instant:
    from app.cortex import jot

    return Instant([("list_reminders", {"only_here": True})], lambda found: _left(siris, _rows(found), m.group("what") or ""))


def _degrees(value: Any) -> float:
    if isinstance(value, bool):
        raise _Miss
    return float(value)


def _set_to(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    heaters = [s for s in clarify.states(siris) if s["entity_id"].startswith("climate.")]
    words = [w for w in m.group("name").lower().split() if w not in ("heater", "heating", "thermostat", "aircon", "air", "con", "ac")]
    heaters = clarify.matching(heaters, " ".join(words), ("climate",)) if words else heaters
    if len(heaters) != 1:
        return None

    def say(found: Any) -> str:
        if found.get("state") == "off":
            return f"The {clarify.label(heaters[0])} is off."
        attributes = found["attributes"]
        there = f", and it's {_degrees(attributes['current_temperature']):g}° there now" if attributes.get("current_temperature") is not None else ""
        return f"The {clarify.label(heaters[0])} is set to {_degrees(attributes['temperature']):g}°{there}."

    return Instant([("home_assistant_get_state", {"entity_id": heaters[0]["entity_id"]})], say)


def _inside(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    states, room = [s for s in clarify.states(siris) if s.get("state") not in ("unavailable", "unknown")], (m.group("room") or "").lower()
    heat = [s for s in states if s["entity_id"].startswith("climate.") and (s.get("attributes") or {}).get("current_temperature") is not None]
    sensors = [s for s in states if s["entity_id"].startswith("sensor.") and (s.get("attributes") or {}).get("device_class") == "temperature"]
    if room:   # that room's own sensor, or its heater's
        found = clarify.matching(sensors, f"{room} temperature", ("sensor",)) or clarify.matching(sensors, room, ("sensor",)) or clarify.matching(heat, room, ("climate",))
        if len(found) != 1:
            return None
    else:
        found = heat
        if not 1 <= len(found) <= 5:
            return None

    def say(*now: Any) -> str:
        parts = []
        for s, n in zip(found, now, strict=True):
            value = _degrees(n["attributes"]["current_temperature"] if s["entity_id"].startswith("climate.") else n["state"])
            unit = str((n.get("attributes") or {}).get("unit_of_measurement") or "°C")
            parts.append(f"{value:g} {unit}" + (f" in the {room}" if room else f" at the {clarify.label(s)}"))
        return f"It's {_join(parts)}."

    return Instant([("home_assistant_get_state", {"entity_id": s["entity_id"]}) for s in found], say)


_STEPS = _rx(r"how many steps (?:have i (?:done|taken|got|walked)|did i do)(?: so far)?(?: today)?|what(?:'s| is) my step count(?: today)?")


def _steps(siris: "SirisAI", m: re.Match[str]) -> Instant:
    return Instant([("health_overview", {})], lambda found: f"{round(_degrees(found['steps_today'])):,} steps so far today.")


_NIGHT = re.compile(r"^(?:good ?night|night night|nighty night|sleep well|i'm (?:going|off|heading) to (?:bed|sleep)|i'm (?:turning in|hitting the (?:hay|sack))|(?:it's )?(?:bed ?time|time for bed)|heading to bed)(?:,? (?:siris|mate|all))?$", re.I)
_OUT = re.compile(r"^(?:i'm |we're )?(?:(?:heading|going|popping|off) out|leaving(?: (?:home|the house))?(?: now)?|off to (?:work|the shops?|the gym)|leaving for (?:work|the (?:shops?|gym|day))|heading (?:off|to (?:work|the shops?|the gym)))(?: now)?$", re.I)
_ALL_OFF = re.compile(r"^(?:(?:turn|switch|shut) (?:everything|it all) off|(?:turn|switch|shut) off everything|everything off)$", re.I)
_ANYTHING = _rx(r"(?:is there )?any(?:thing| news)(?: else)? (?:i (?:need to|should) know(?: about)?|(?:that )?needs? (?:me|my attention|doing|attention))|what(?:'s| is) (?:going on|happening)(?: at home)?|what did i miss|"
                r"is everything (?:ok(?:ay)?|all right|alright|fine|good)|(?:are there )?any (?:alerts|problems|issues|warnings)|what needs (?:my attention|doing|me)")


def _own(siris: "SirisAI", *names: str) -> bool:
    """You have a scene or protocol for this yourself."""
    from app.protocols import service as protocols

    if siris.tools.get("run_protocol") is not None and any(p["name"] in names and protocols.is_active(siris, p["name"]) for p in siris.protocols.list()):
        return True
    return any(re.sub(r"\W", "", str(s["name"]).lower()) in {n.replace("_", "") for n in names} for s in siris.scenes.list_scenes())


def _shall_i(siris: "SirisAI", heaters: bool) -> tuple[list[Any], str]:
    from app.cortex import offer

    if heaters and offer.others_home(siris):
        return [], ""
    steps, names = offer.turn_off(siris, heaters=heaters)
    what = f"the {names[0]}" if len(names) == 1 else "them" if len(names) <= 6 else f"all {len(names)} of them"
    return steps, f"Shall I turn {what} off?"


def _night(siris: "SirisAI") -> Instant | None:
    if _own(siris, "goodnight", "good_night", "bedtime", "night"):
        return None

    def say(found: Any) -> str:
        parts = ["Good night."]
        lights = list(found.get("lights_on") or [])
        on = [*lights, *(f"{n} (playing)" if n in lights else n for n in found.get("media_playing") or [])]   # 4.108.0: the same room was listed twice
        if on:
            parts.append(f"Still on: {_some(on, 6)}.")
        left = {"Unlocked": list(found.get("unlocked") or []), "Open": list(found.get("covers_open") or [])}
        other = []
        for warning in found.get("house_warnings") or []:   # "Open: Back Door, Laundry Window"
            word, _, names = str(warning).partition(": ")
            if word in left and names:
                left[word] += [n for n in names.split(", ") if n not in left[word]]
            else:
                other.append(str(warning).rstrip("."))
        if found.get("couldnt_check"):
            other.insert(0, f"Home Assistant didn't answer about {_some(list(found['couldnt_check']), 6)}, so check yourself")
        parts += [f"{word}: {_some(names, 6)}." for word, names in left.items() if names] + [f"{w}." for w in other[:3]]
        if found.get("all_clear"):
            parts.append("Everything's off and locked up." if found.get("locks", 1) else "Everything's off.")
        ahead = found.get("tomorrow") or {}
        soon = [str(ahead["first_event"])] if ahead.get("first_event") else []
        soon += [str(ahead["weather"])] if ahead.get("weather") else []
        if soon:
            parts.append(f"Tomorrow: {'; '.join(soon)}.")
        if ahead.get("reminders"):
            parts.append(f"Reminder{'s' if len(ahead['reminders']) > 1 else ''}: {'; '.join(str(r).rstrip('. ') for r in ahead['reminders'][:3])}.")
        return " ".join(parts) + _unread(siris)

    return Instant([("bedtime_check", {})], say, offer=lambda: _shall_i(siris, False))


def _heading_out(siris: "SirisAI") -> Instant | None:
    if _own(siris, "away", "leaving", "leaving_home", "leave"):
        return None
    return Instant([("departure_check", {})], lambda found: str(found["summary"]).replace(" -- ", ": "), offer=lambda: _shall_i(siris, True))


def _everything_off(siris: "SirisAI") -> Instant | None:
    """"Turn everything off" (4.89.0): what that would be is said first, then it's asked."""
    from app.cortex import clarify, offer

    steps, names = offer.turn_off(siris, heaters=True)
    names = [f"{n} (playing)" if n in names[:i] else n for i, n in enumerate(names)]
    if not names:   # 4.105.2: the model, asked instead, turned off every light there is
        return Instant([], lambda: "Nothing I can see is on.") if getattr(siris, "_home_assistant_client", None) is not None and clarify.states(siris) else None
    return Instant([], lambda: f"Still on: {_some(names, 8)}.", offer=lambda: (steps, f"Shall I turn {'it' if len(names) == 1 else 'both' if len(names) == 2 else f'all {len(names)}'} off?"))


def _anything(siris: "SirisAI", m: re.Match[str]) -> Instant:
    return Instant([("attention_summary", {})], lambda found: str(found["text"]))


_SAID_BACK = [(re.compile(r"^(?:thanks?(?: you)?|cheers|ta)(?: (?:so much|a lot|heaps|siris|mate|very much))*$", re.I), "You're welcome."),
              (re.compile(r"^(?:(?:that's |ok(?:ay)? |oh )*(?:perfect|great|nice|lovely|awesome|excellent|brilliant|beautiful|good job|nice one|well done|much better|that's better))(?: (?:thanks?|thank you|siris|mate))*$", re.I), "Good."),   # 4.119.0
              (re.compile(r"^(?:never ?mind|forget it|don't worry(?: about it)?|stop|cancel that|nothing)$", re.I), "Okay.")]


_HELLO = re.compile(r"^(?:(?:hi|hello|hey|heya|g'?day|howdy|good (?:morning|afternoon|evening)|morning|afternoon|evening)(?: there| again| siris| sirisai| jarvis| mate)*)$", re.I)
_HOW_YOU = re.compile(r"^(?:(?:hi|hello|hey)[, ]+)?how(?:'s it going| are you(?: going| doing)?(?: today| going)?| are things with you)(?: siris| jarvis| mate)?$", re.I)
_WHO_YOU = re.compile(r"^(?:who are you|what are you|what(?:'s| is) your name|are you (?:jarvis|siris|a robot|an ai|real))$", re.I)


def _south(siris: "SirisAI") -> bool:
    where = getattr(siris.settings, "weather_latitude", None)
    return float(where) < 0 if where else siris.settings.timezone.startswith(("Australia/", "Pacific/Auckland", "Africa/Johannesburg", "America/Sao_Paulo", "America/Argentina", "America/Santiago"))


def _small_talk(siris: "SirisAI", text: str) -> str | None:
    """4.121.0: "hello", without waking the model for it."""
    hour = _now(siris).hour
    if _HELLO.match(text):
        part = re.search(r"morning|afternoon|evening", text, re.I)
        if part and _own(siris, part.group(0).lower(), f"good_{part.group(0).lower()}"):
            return None   # a routine of yours goes by that name
        return f"Good {'morning' if 4 <= hour < 12 else 'afternoon' if 12 <= hour < 17 else 'evening'}. What can I do for you?"
    if _HOW_YOU.match(text):
        return "All in order here, thank you. What can I do for you?"
    if re.match(r"^(?:are you (?:there|listening|awake|still there|around|on|up)|(?:can|do) you hear me|you there)$", text, re.I):
        return "I'm here. What can I do for you?"
    if re.match(r"^who (?:made|built|created|wrote|programmed) you$", text, re.I):
        return "I was built for this house: a program that runs on your own server, with a language model to help."
    if _WHO_YOU.match(text):
        return "I'm SirisAI, your assistant. I look after the house, the servers and your day. Ask \"what can you do?\" for some of it."
    return None


_NO = re.compile(r"^(?:no|nope|nah|no,? thanks?|no,? thank you)$", re.I)


def _said_no(siris: "SirisAI", conversation_id: str | None) -> str:
    """4.105.2: a bare "no" that answers nothing SirisAI asked. The model searched the web for "no", or said it had done the
    very thing that was turned down."""
    from app.cortex import corrected

    did = conversation_id is not None and corrected.did_something(siris, conversation_id, datetime.now(UTC))
    return "Okay. If you want that put back, say \"undo that\"." if did else "Okay."


def quick_lock_up() -> re.Pattern[str]:
    from app.cortex.quick import _LOCK_UP

    return _LOCK_UP


_ABLE = _rx(r"what (?:can|do) you do|what are you able to do|what can i (?:ask|say)(?: (?:you|to you))?|help(?: me)?|what else can you do|what are you good (?:at|for)")
# (what it needs, what it is, things to say)
_ABILITIES = [
    (("home_assistant_call_service",), "The house", ["turn off the lounge lights", "turn off all the lights except the lamp", "it's too dark in here", "what's still on?"]),
    (("home_history",), "What the house has been doing", ["when did the front door last open?", "what happened while I was out?"]),
    (("phone_ring", "trip_time"), "Phones and getting home", ["find my phone", "tell Sam I'm running late", "how long to get to work?"]),
    (("my_places",), "Getting there", ["the gym is in Geelong", "when should I leave to get to the gym by 5?", "how far is Ballarat?"]),
    (("tautulli_watched",), "What you've watched", ["have I seen Dune?", "what episode of The Office am I up to?", "what was I watching last night?"]),
    (("public_holidays",), "Public holidays", ["when's the next public holiday?", "is Monday a public holiday?"]),
    (("when_happens",), "Doing something when something happens", ["when I get home turn on the lights", "tell me when the washing machine finishes", "what's planned?"]),
    (("set_reminder",), "Reminders and timers", ["remind me to call the bank tomorrow at 9", "set a timer for 10 minutes"]),
    (("calendar_upcoming_events",), "Your calendar", ["what's on tomorrow?", "when am I free on Friday?"]),
    (("home_assistant_add_todo_item",), "Lists", ["add milk to the shopping list", "we're out of milk"]),
    (("email_search", "email_list_unread"), "Email", ["any new emails?", "who hasn't replied to me?"]),
    (("look_into",), "Research", ["look into quiet pond pumps and get back to me"]),
    (("email_read",), "About what it just said", ["read the first one", "reply saying Thursday suits", "where's the second one?", "remind me an hour before it"]),
    (("health_overview",), "Health", ["how did I sleep this week?", "is my resting heart rate going up?", "tag last night as busy mind"]),
    (("music_play",), "Music", ["play some jazz in the lounge", "who sings this?", "move the music to the kitchen"]),
    (("announce",), "Announcements", ["tell everyone dinner's ready"]),
    (("sirisos_facts",), "Your tasks", ["what's overdue?", "add a task to call the bank on Friday", "tick off call the bank", "move everything overdue to tomorrow"]),
    (("gym_sessions",), "The gym", ["what did I do at the gym on Friday?", "what's my bench max?", "how many workouts this month?"]),
    (("sirisos_facts",), "Your money and your year", ["what did I spend on fuel last month?", "what's left in groceries?", "how are my goals going?", "what did I do last Saturday?"]),
    (("health_log",), "Logging", ["I had a coffee", "log 500 ml of water", "I weigh 82.5"]),
    (("did_it",), "When you last did it", ["I changed the water filter", "when did I last change the water filter?"]),
    (("set_manner",), "How I talk to you", ["bring Jarvis back", "talk plainly", "call me Alex"]),
    (("lend",), "Who has what", ["I lent the drill to Sam", "who has my drill?"]),
    (("my_lists",), "Your own lists", ["make a packing list", "add sunscreen to the packing list", "what's left to pack?", "go through my packing list"]),
    (("cook",), "Cooking", ["let's cook pancakes", "next", "make it for six", "add the ingredients to my list"]),
    (("teach_phrase",), "Your own phrases", ["when I say movie time, dim the lounge lights", "what couldn't you do this week?"]),
    (("plex_search", "sonarr_queue", "radarr_queue"), "TV and films", ["what's playing on Plex?", "what's downloading?"]),
    (("docker_list_containers", "ssh_server_health"), "Your servers", ["is everything ok with the server?", "which containers are down?", "why is the server slow?", "did the backups run?"]),
    (("brain_ask", "brain_search", "remember"), "What you've told me", ["remember my passport is in the top drawer", "where's my passport?", "what do you remember about me?", "forget where I parked"]),
]


def _able(siris: "SirisAI", m: re.Match[str]) -> Instant:
    """"What can you do?" (4.94.0): only what's set up here, with things to say. A model lists what it imagines."""
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    have = [(what, say) for tools, what, say in _ABILITIES if any(siris.tools.get(t) is not None and t not in hidden for t in tools)]

    def said() -> str:
        if not have:
            return "I can chat and answer questions. Nothing else is set up yet: connect Home Assistant, a calendar or email in Settings."
        return "Here's some of what I can do. Just say it:\n" + "\n".join(f"- **{what}:** " + ", ".join(f"\"{s}\"" for s in say) for what, say in have)

    return Instant([], said)


_PLANNED = _rx(r"what(?:'s| is| have you got)(?: still)? (?:planned|scheduled|waiting|coming up later)(?: to happen| for later| next)?|what are you (?:going to do|waiting for|doing later)(?: later)?|"
               r"what (?:have i|did i) (?:asked|ask|told|tell) you to do(?: later)?|(?:what|which) (?:automations?|timers?|plans?|schedules?) (?:have you (?:got|made|set(?: up)?)|are (?:there|set|on|running)|did you make|do (?:i|we|you) have|have (?:i|we) got)|what (?:happens|do you do|runs) (?:automatically|by itself|every ?day|every (?:night|morning|week)|on a schedule)|(?:list|show)(?: me)? (?:my |the |your )?(?:plans|automations|schedules|timers)")


def _planned(siris: "SirisAI", m: re.Match[str]) -> Instant:
    """"What's planned?" (4.95.0): once, when something happens, and every time (app/cortex/plans.py)."""
    from app.cortex import plans

    return Instant([("planned_actions", {})], lambda _found: plans.said_now(siris))


_SHAPES: list[tuple[str, re.Pattern[str], Callable[["SirisAI", re.Match[str]], Instant | None]]] = [
    ("calendar", _CALENDAR, _calendar),
    ("weather", _WEATHER, lambda s, m: _forecast(s, m.group("when") or m.group("when2"), False)),
    ("weather", _WEATHER_NOW, _weather_now),
    ("rain", _RAIN, lambda s, m: _forecast(s, m.group("when") or m.group("when2") or "today", True)),
    ("able", _ABLE, _able),
    ("planned", _PLANNED, _planned),
    ("lights", _LIGHTS, _lights),
    ("secure", _SECURE, _secure),
    ("lock up", quick_lock_up(), _secure),
    ("who", _WHO, _who),
    ("sun", _SUN, _sun),
    ("home", _IS_HOME, _is_home),
    ("playing", _PLAYING, _playing),
    ("music", _MUSIC, _music),
    ("plex", _PLEX, _plex),
    ("watched", _WATCHED, _watched),
    ("episodes", _EPISODES, _episodes),
    ("what is coming out", _COMING, _coming),
    ("downloads", _DOWNLOADS, _downloads),
    ("email", _EMAIL, _email),
    ("waiting", _WAITING, lambda s, m: _waiting(s, m, "waiting_on")),
    ("owed", _OWED, lambda s, m: _waiting(s, m, "to_answer")),
    ("find email", _FIND_MAIL, _find_mail),
    ("heard", _HEARD, _heard),
    ("reminders", _REMINDERS, _reminders),
    ("bills", _BILLS, _bills),
    ("parcels", _PARCELS, _parcels),
    ("next", _NEXT, _next),
    ("hot", _HOT, lambda s, m: _forecast(s, m.group("when") or m.group("when2") or "today", False)),
    ("jacket", _JACKET, _jacket), ("what to wear", _WEAR, _jacket),
    ("list", _ON_LIST, _on_list),
    ("timer", _TIMER_LEFT, _timer_left),
    ("set to", _SET_TO, _set_to),
    ("inside", _INSIDE, _inside),
    ("steps", _STEPS, _steps),
    ("anything", _ANYTHING, _anything),
    ("sleep", _SLEEP, lambda s, m: _health(s, m, True)),
    ("readiness", _READY, lambda s, m: _health(s, m, False)),
    ("server", _SERVER, _server),
    ("updates", _UPDATES, _updates),
    ("time", _TIME, _time),
    ("date", _DATE, _date),
    ("looking", _LOOKING, _looking),
    ("week", _WEEK, _week),
    ("fit", _FIT, _fit),
    ("free when", _FREE_WHEN, _free_when),
    ("free", _FREE, _free),
    ("time when", _TIME_WHEN, _time_when), ("when is", _WHEN_IS, _when_is), ("with whom", _WITH, _with_whom),
    ("state", _IS_IT, _is_it),   # last: "is the server up" isn't a light
]


def all_lights_off(text: str) -> bool:
    return bool(_ALL_LIGHTS.match(_tidy(text))) and bool(re.search(r"\boff\b", text, re.I))


def _tidy(text: str) -> str:
    return " ".join((text or "").replace("\u2019", "'").split())


_AGAIN = re.compile(r"^(?:say (?:that|it) again|repeat (?:that|it)|what did you (?:just )?say|(?:sorry,? )?i didn't (?:hear|catch) (?:that|you)|come again|pardon(?: me)?)$", re.I)


_WHAT_HEARD = re.compile(r"^what did (?:you (?:just )?(?:hear|think i said)|i just say)$", re.I)


def _last_said(siris: "SirisAI", conversation_id: str | None, role: str = "assistant") -> str | None:
    if not conversation_id:
        return None
    said = [m for m in siris.conversation.get_messages(conversation_id)[-12:] if m["role"] == role and (m.get("content") or "").strip()]
    if role == "user" and said and _WHAT_HEARD.match(_tidy(str(said[-1]["content"])).strip(" ?.!")):   # this very question
        said.pop()
    text = str(said[-1]["content"]) if said else ""
    return None if not text or text.startswith("[") else text


def match(siris: "SirisAI", text: str, conversation_id: str | None = None) -> Instant | None:
    """How to answer `text` without the model, or None."""
    if not siris.settings.quick_commands:
        return None
    said_ = text
    from app.cortex.spoken import apostrophes

    text = apostrophes(_tidy(text))
    if not text or len(text) > 90:
        return None
    for shape, reply in _SAID_BACK:
        if shape.match(text.strip(" .!")):
            return Instant([], lambda said=reply: said)
    if (chat := _small_talk(siris, text.strip(" .!?"))) is not None:
        return Instant([], lambda: chat)
    if _NO.match(text.strip(" .!")):
        return Instant([], lambda: _said_no(siris, conversation_id))
    from app.cortex import carry_on, everyday, here, spoken, sums

    from app.cortex import outside

    text = carry_on.asked_first(siris, conversation_id, text.strip(" .!?")) or text
    if found := _find(siris, outside.same(spoken.tidy(text)), outside.SHAPES):   # 4.103.0: "this afternoon", before it's put as "today"
        return found
    plain = spoken.tidy(text)
    of_it = spoken.asked_of_it(siris, conversation_id, plain)
    if of_it != plain and conversation_id:
        carry_on.remember(siris, conversation_id, said_, of_it)   # 4.131.0: "is it on?", then "what about the office one?"
    text = carry_on.named_days(everyday.same(of_it), _now(siris).date())
    if (filled := here.fill(text)) != text and (found := _find(siris, filled)):   # "in here" is the room you're in
        return found
    if _AGAIN.match(text) and (last := _last_said(siris, conversation_id)):   # 4.91.0
        return Instant([], lambda: last, as_is=True)
    if _WHAT_HEARD.match(text) and (before := _last_said(siris, conversation_id, "user")):   # 4.99.0
        return Instant([], lambda: f"I heard: \"{before}\".")
    if (worked := sums.answer(text, _now(siris).date()) or sums.known(text, _now(siris).date(), _south(siris)) or sums.cups(text) or sums.chance(text) or sums.clock_left(text, _now(siris))) is not None:   # 4.87.0
        return Instant([], lambda: worked)
    if m := re.match(r"^(?:tell me|let me know|check|see) (?:if|whether) (?P<name>(?:the |my )?.+?) (?P<be>is|are) (?P<state>on|off|open|closed|shut|locked|unlocked)$", text, re.I):
        text = f"{m.group('be')} {m.group('name')} {m.group('state')}"   # 4.94.0: they want to know now
    from app.cortex import worked   # 4.107.0

    if found := worked.question(siris, conversation_id, text):
        return found
    from app.cortex import that   # 4.101.0: "where's the second one?", "read me the first one"

    if found := that.question(siris, conversation_id, text) or _find(siris, text) or _both(siris, text):
        return found
    from app.cortex import followed   # 4.95.0: "and yesterday?"

    whole = followed.question(siris, conversation_id, said_, lambda t: _find(siris, t), _all_shapes())
    if whole and conversation_id:
        carry_on.remember(siris, conversation_id, said_, whole)   # 4.119.0: for the next one to lean on
    return _find(siris, whole) if whole else None


def _all_shapes() -> list[tuple[str, re.Pattern[str], Callable[["SirisAI", re.Match[str]], Instant | None]]]:
    from app.cortex import agenda, anchored, compare, cooking, counting, films, odds, scripts, shelf, shopping, around, back_then, cause, comforts, day, devices, due, everyday, facts, house_history, kept, lately, learned, machine_runs, machines, mine, not_here, noticed, outside, overall, own_lists, owing, phones, presents, places, holidays, watched, premises, recap, rooms, screens, spaces, tagged, tasks, taught, told_before, trends, warming, worked

    return [*taught.SHAPES, *due.SHAPES, *odds.SHAPES, *shopping.SHAPES, *presents.SHAPES, *counting.SHAPES, *places.SHAPES, *holidays.SHAPES, *watched.SHAPES, *cooking.SHAPES, *overall.SHAPES, *anchored.SHAPES, *cause.SHAPES, *warming.SHAPES, *back_then.SHAPES, *noticed.SHAPES, *spaces.SHAPES, *worked.SHAPES, *owing.SHAPES, *lately.SHAPES, *machine_runs.SHAPES, *kept.SHAPES, *tagged.SHAPES, *learned.SHAPES, *shelf.SHAPES, *scripts.SHAPES, *tasks.SHAPES, *agenda.SHAPES, *trends.SHAPES, *compare.SHAPES, *machines.SHAPES, *rooms.SHAPES, *outside.SHAPES, *facts.SHAPES, *screens.SHAPES, *premises.SHAPES, *mine.SHAPES, *day.SHAPES, *house_history.SHAPES, *not_here.SHAPES, *recap.SHAPES, *around.SHAPES, *everyday.SHAPES, *_SHAPES, *compare.LAST, *phones.SHAPES, *devices.SHAPES, *comforts.SHAPES, *kept.WHICH, *tasks.LAST, *told_before.SHAPES, *own_lists.SHAPES, *films.SHAPES, *day.LAST]


def _find(siris: "SirisAI", text: str, shapes: list[Any] | None = None) -> Instant | None:
    hidden: set[str] | None = None
    gone: httpx.TransportError | None = None
    plain: list[tuple[str, re.Pattern[str], Callable[["SirisAI", re.Match[str]], Instant | None]]] = [
        ("night", _NIGHT, lambda s, m: _night(s)), ("out", _OUT, lambda s, m: _heading_out(s)), ("everything off", _ALL_OFF, lambda s, m: _everything_off(s))]
    for _, shape, build in shapes if shapes is not None else [*plain, *_all_shapes()]:
        m = shape.match(text)
        if m is None:
            continue
        try:
            found = build(siris, m)
        except httpx.TransportError as exc:   # 4.132.0: it needed the cameras to tell, say, and it may be one of the others
            from app.cortex import away

            if away._unreachable(siris, exc):  # noqa: SLF001 - the house: nothing after this would know better
                raise
            gone = gone or exc
            continue
        if found is None:
            continue
        if hidden is None:
            hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
        usable = [siris.tools.get(name) is not None and name not in hidden for name, _ in found.calls]
        if not all(usable) and not (found.optional and any(usable)):
            continue
        found.skipped = [i for i, ok in enumerate(usable) if not ok]
        return found
    if gone is not None:
        raise gone
    return None


_LEADS = re.compile(r"^(?:what(?:'s| is)|is|are|how(?:'s| is)|when(?:'s| is))\b", re.I)


def _both(siris: "SirisAI", text: str) -> Instant | None:
    """Two or three questions in one (4.94.0): "what's the weather and what's on my calendar today?". Every one has to be
    one it knows; otherwise the whole of it is the model's."""
    parts = [p.strip(" ,") for p in re.split(r",? and (?:also )?|, ", text) if p.strip(" ,")]
    if not 2 <= len(parts) <= 3:
        return None
    lead = _LEADS.match(parts[0])
    found: list[Instant] = []
    for i, part in enumerate(parts):
        one = _find(siris, part) or (_find(siris, f"{lead.group(0)} {part}") if i and lead else None)   # "what's the time and the date"
        if one is None or not one.calls and one.offer is not None:
            return None
        found.append(one)

    def say(*results: Any) -> str:
        out, at = [], 0
        for one in found:
            out.append(str(one.say(*results[at:at + len(one.calls)])))
            at += len(one.calls)
        return " ".join(out)

    skipped, at = [], 0
    for one in found:
        skipped += [at + i for i in one.skipped]
        at += len(one.calls)
    return Instant([c for one in found for c in one.calls], say, skipped=skipped)


def needs(siris: "SirisAI", text: str) -> list[str]:
    """The tools a known question reads, when none of them is set up here; [] when it can be answered (or isn't known)."""
    text = _tidy(text)
    for _, shape, build in _SHAPES[:-1]:
        m = shape.match(text)
        found = build(siris, m) if m else None
        if found is not None and found.calls:
            missing = [name for name, _ in found.calls if siris.tools.get(name) is None]
            return missing if len(missing) == len(found.calls) else []
    return []


def answer(siris: "SirisAI", found: Instant, run: Callable[[str, dict[str, Any]], Any]) -> tuple[str | None, list[tuple[str, dict[str, Any], Any]]]:
    """(what to say, the calls that ran). None when it's for the model after all: a tool failed, or said something odd."""
    ran: list[tuple[str, dict[str, Any], Any]] = []
    results: list[Any] = []
    for i, (name, arguments) in enumerate(found.calls):
        if i in found.skipped:
            results.append(None)
            continue
        try:
            output = run(name, arguments)
        except Exception:  # noqa: BLE001 - the model explains what's wrong, as it did before
            if not found.optional:
                return None, ran
            results.append(None)
            continue
        ran.append((name, arguments, output))
        results.append(output)
    try:
        return found.say(*results), ran
    except (_Miss, KeyError, TypeError, ValueError, IndexError, AttributeError):
        return None, ran


__all__ = ["Instant", "match", "answer", "needs", "all_lights_off"]
