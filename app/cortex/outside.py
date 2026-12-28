"""Weather questions that need the hours, answered as asked (4.103.0).

"What time will it rain?", "should I hang the washing out?", "will it be cold tonight?", "is it warmer than yesterday?":
the day's forecast can't say, so a model guessed. These read the hourly forecast and work it out here. "What's the weather
in Sydney?" got the weather at home; it now looks the place up.

What counts as rain, as a drying day and as too hot is at the top, in one place.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import _DAYS, Instant, _clock, _day, _Miss, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

LIKELY, MAYBE = 50, 30          # percent chance of rain in an hour
DRY_CHANCE, DRY_MM = 30, 0.2    # an hour that counts as dry
DRYING_HOURS = 3
TOO_HOT, TOO_COLD, TOO_WINDY = 32, 7, 40
PARTS = {"morning": (6, 12), "afternoon": (12, 18), "evening": (17, 23), "night": (18, 30)}   # 30: until 6 the next morning
_DAY = r"(?:today|tonight|tomorrow|(?:on |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
_W = rf"(?P<when>(?:{_DAY}|this)(?: (?:morning|afternoon|evening|night))|{_DAY}|later(?: on| today)?|overnight)"

Hour = tuple[datetime, dict[str, Any]]


def _hours(found: Any) -> list[Hour]:
    rows = found.get("hours") if isinstance(found, dict) else None
    out = [(datetime.fromisoformat(str(h["time"])).replace(tzinfo=None), h) for h in rows or [] if isinstance(h, dict) and h.get("time") and h.get("temperature_c") is not None]
    if not out:
        raise _Miss
    return out


def _local(siris: "SirisAI") -> datetime:
    return _now(siris).replace(tzinfo=None)


def _between(siris: "SirisAI", when: str | None) -> tuple[datetime, datetime, str] | None:
    """(from, to, how to say it) for "tomorrow afternoon", "tonight", "Friday"; the part that's gone is left out."""
    now = _local(siris)
    words = re.sub(r"^(?:on|this) (?=\w+day)", "", (when or "today").lower()).split()
    part = next((w for w in words if w in PARTS), None)
    first = words[0]
    if first in ("tonight", "overnight"):
        day, part, said = now.date(), "night", "tonight"
        if now.hour < 5:   # "tonight" at 2 am is the rest of this night
            day -= timedelta(days=1)
    elif first in ("today", "this", "later"):
        day, said = now.date(), f"this {part}" if part and part != "night" else "tonight" if part else "today"
    elif first == "tomorrow":
        day, said = now.date() + timedelta(days=1), f"tomorrow{f' {part}' if part else ''}"
    elif first in _DAYS:
        day = now.date() + timedelta(days=(_DAYS.index(first) - now.weekday()) % 7)
        said = f"on {first.title()}{f' {part}' if part else ''}"
    else:
        return None
    a, b = PARTS[part] if part else (0, 24)
    midnight = datetime(day.year, day.month, day.day)
    start, end = max(midnight + timedelta(hours=a), now.replace(minute=0, second=0, microsecond=0)), midnight + timedelta(hours=b)
    return (start, end, said) if start < end else None


def _in(hours: list[Hour], start: datetime, end: datetime) -> list[Hour]:
    found = [h for h in hours if start <= h[0] < end]
    if not found:
        raise _Miss
    return found


def _chance(h: dict[str, Any]) -> int:
    return round(h.get("rain_chance_percent") or 0)


def _wet(h: dict[str, Any]) -> bool:
    return _chance(h) >= LIKELY or (h.get("rain_mm") or 0) >= 0.3 and _chance(h) >= MAYBE


def _dry(h: dict[str, Any]) -> bool:
    return _chance(h) < DRY_CHANCE and (h.get("rain_mm") or 0) < DRY_MM


def _temps(rows: list[Hour]) -> list[float]:
    return [float(h["temperature_c"]) for _, h in rows]


def _said_day(at: datetime, now: datetime) -> str:
    return "" if at.date() == now.date() else f" {_day(at.date(), now.date())}"


def _ask(siris: "SirisAI", end: datetime, past: int = 0) -> list[tuple[str, dict[str, Any]]]:
    days = (end.date() - _local(siris).date()).days + 1
    return [("weather_hours", {"days": max(2, min(7, days)), **({"past_days": past} if past else {})})]


# ---- rain ----

_RAIN_AT = _rx(rf"(?:when|what time)(?:'s| is| will| does)? (?:it |the rain )?(?:going to |meant to |supposed to |due to )?(?:start(?:s|ing)? )?(?:to )?(?:rain(?:ing)?|arrive|start|come)(?: {_W})?|when(?:'s| is) (?:the )?(?:next )?rain(?: (?:coming|due))?|how long (?:until|till|before) it rains")
_RAIN_STOP = _rx(r"when (?:will|does|is) (?:it|the rain) (?:going to )?(?:stop|clear(?: up)?|ease(?: off| up)?|end|finish)(?: raining)?|how long (?:will|is) (?:it|the rain) (?:going to )?(?:rain|last|keep raining)(?: for)?|will (?:it|the rain) (?:stop|clear up)(?: raining)?(?: soon)?")
_RAIN_IN = _rx(rf"(?:will it|is it going to|is it likely to|is there going to be|is it meant to) rain {_W}|(?:do|will|should) i (?:need|take|bring|pack) (?:an |my )?umbrella {_W.replace('<when>', '<when2>')}")


def _rain_at(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now, span = _local(siris), _between(siris, m.group("when")) if m.group("when") else None
    if m.group("when") and span is None or re.search(r"\b(?:it|the rain) (?:arrive|come)\b", m.group(0)) and "rain" not in m.group(0) or not re.search("rain", m.group(0), re.I):
        return None
    start, end = (span[0], span[1]) if span else (now.replace(minute=0, second=0, microsecond=0), now + timedelta(hours=48))

    def say(found: Any) -> str:
        rows = _in(_hours(found), start, end)
        wet = next((h for h in rows if _wet(h[1])), None)
        where = span[2] if span else "in the next two days"
        if wet is None:
            top = max(rows, key=lambda h: _chance(h[1]))
            if _chance(top[1]) < 15:
                return f"No rain in sight {where}."
            return f"It may not rain {where}. The most likely time is {_clock(top[0])}{_said_day(top[0], now)}, at {_chance(top[1])}%."
        if wet[0] <= now:
            return f"It's likely raining about now: {_chance(wet[1])}% this hour."
        return f"Around {_clock(wet[0])}{_said_day(wet[0], now)}: {_chance(wet[1])}% chance."

    return Instant(_ask(siris, end), say)


def _rain_stop(siris: "SirisAI", m: re.Match[str]) -> Instant:
    now = _local(siris)
    start = now.replace(minute=0, second=0, microsecond=0)

    def say(found: Any) -> str:
        rows = _in(_hours(found), start, start + timedelta(hours=40))
        if not any(_wet(h) for _, h in rows[:2]):
            return "It isn't forecast to be raining now, or in the next hour."
        for i, (at, _) in enumerate(rows):
            if i and all(_chance(h) < 40 and not _wet(h) for _, h in rows[i:i + 2]):
                return f"It should ease around {_clock(at)}{_said_day(at, now)}."
        return "Not in the next day and a half, by the forecast."

    return Instant(_ask(siris, start + timedelta(hours=40)), say)


def _rain_in(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    when = m.group("when") or m.group("when2")
    if re.fullmatch(_DAY, when, re.I) and when.lower() != "tonight":
        return None   # a whole day is the daily forecast's
    span = _between(siris, when)
    if span is None:
        return None
    start, end, said = span

    def say(found: Any) -> str:
        top = max(_in(_hours(found), start, end), key=lambda h: (_chance(h[1]), h[1].get("rain_mm") or 0))
        chance = _chance(top[1])
        lead = "Yes, probably" if chance >= 60 or _wet(top[1]) else "Maybe" if chance >= MAYBE else "Unlikely"
        return f"{lead}: {f'up to {chance}% around {_clock(top[0])}' if chance >= 10 else 'next to no chance'} {said}."

    return Instant(_ask(siris, end), say)


# ---- is it a good time to... ----

_DO = r"(?:walk|run|jog|ride|bike ride|cycle|swim|picnic|bbq|barbecue|barbie|garden(?:ing)?|paint(?:ing)?|mow(?:ing)?|be outside|sit outside|eat outside|wash the car|clean the (?:windows|gutters)|go outside|the beach|go to the beach)"
_WASHING = r"(?:the |my |some )?(?:washing|laundry|clothes|sheets|towels)"
_HANG = _rx(rf"(?:should|can|could|shall|is it (?:ok|okay|fine|safe|worth it) to|do i|would you) (?:i )?(?:hang|put|leave|peg) (?:out )?{_WASHING}(?: out| outside| on the line)?(?: {_W})?|will (?:the |my )?(?:washing|laundry|clothes) dry(?: (?:outside|out))?(?: {_W.replace('<when>', '<when2>')})?"
            rf"|is (?:it|today|tomorrow) (?:a )?(?:good|ok|okay|nice) (?:day|time|weather)?(?: (?:to|for) )?(?:do |dry |hang(?:ing)?(?: out)? |drying )?{_WASHING}(?: out)?(?: {_W.replace('<when>', '<when3>')})?")
_GOOD = _rx(rf"is (?P<be>it|today|tomorrow) (?:going to be |gonna be )?(?:a )?(?:good|ok|okay|nice|fine|right) (?:day|time|weather|enough)?(?: {_W})? ?(?:to|for) (?:go (?:for )?)?(?:an? )?(?P<do>{_DO})(?: (?:the |some )?(?:lawns?|grass|fence|deck|house))?(?: {_W.replace('<when>', '<when2>')})?"
            rf"|when(?:'s| is| should| would| can| could)(?: be)? (?:the best time|a good time|i)(?: {_W.replace('<when>', '<when3>')})? ?(?:to |for )?(?:go (?:for )?)?(?:an? )?(?P<do2>{_DO})(?: (?:the |some )?(?:lawns?|grass|fence|deck|house))?(?: {_W.replace('<when>', '<when4>')})?"
            rf"|(?:should|can|could) i (?:go (?:for )?)?(?:an? )?(?P<do3>{_DO})(?: (?:the |some )?(?:lawns?|grass|fence|deck|house))?(?: {_W.replace('<when>', '<when5>')})?")


def _light(found: Any, on: date) -> tuple[datetime, datetime]:
    """When it's light that day."""
    row = next((s for s in (found.get("sun") or []) if s.get("date") == on.isoformat() and s.get("sunrise") and s.get("sunset")), None)
    midnight = datetime(on.year, on.month, on.day)
    return (datetime.fromisoformat(row["sunrise"]).replace(tzinfo=None), datetime.fromisoformat(row["sunset"]).replace(tzinfo=None)) if row else (midnight + timedelta(hours=7), midnight + timedelta(hours=18))


def _best(rows: list[Hour], ok: Any) -> list[Hour]:
    """The longest run of hours that are all right."""
    best: list[Hour] = []
    run: list[Hour] = []
    for h in rows:
        run = [*run, h] if ok(h[1]) else []
        if len(run) > len(best):
            best = run
    return best


def _daylight(found: Any, on: date, now: datetime, span: tuple[datetime, datetime, str] | None = None) -> list[Hour]:
    rise, down = _light(found, on)
    start, end = max(rise, now.replace(minute=0, second=0, microsecond=0)), down
    if span:
        start, end = max(start, span[0]), min(end, span[1])
    return [h for h in _hours(found) if start <= h[0] and h[0] + timedelta(hours=1) <= end + timedelta(minutes=30)]


def _when_of(m: re.Match[str]) -> str | None:
    named = next((v for k, v in m.groupdict().items() if k.startswith("when") and v), None)
    return named or ("tomorrow" if (m.groupdict().get("be") or "").lower() == "tomorrow" or re.match(r"is tomorrow\b", m.group(0), re.I) else None)


def _hang(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now, when = _local(siris), _when_of(m)
    span = _between(siris, when)
    if span is None or when and re.search(r"night|evening", when, re.I):
        return None
    on, said = span[0].date(), span[2]

    def say(found: Any) -> str:
        rows = _daylight(found, on, now, span)
        dry = _best(rows, _dry)
        if len(dry) >= DRYING_HOURS:
            top, wind = max(_temps(dry)), max(float(h.get("wind_kmh") or 0) for _, h in dry)
            until = dry[-1][0] + timedelta(hours=1)
            lasts = f"dry until about {_clock(until)}" if dry[0] is rows[0] else f"dry from {_clock(dry[0][0])} to {_clock(until)}"
            slow = " It'll dry slowly, though." if top < 14 else " Peg it well: it's windy." if wind >= TOO_WINDY else ""
            return f"Yes, it's {lasts} {said}, with up to {round(top)} °C and {'a good breeze' if wind >= 15 else 'light wind'}.{slow}"
        wet = next((h for h in rows if not _dry(h[1])), None)
        why = f"rain is possible from {_clock(wet[0])} ({_chance(wet[1])}%)" if wet else "there isn't enough daylight left"
        nxt = on + timedelta(days=1)
        later = _best(_daylight(found, nxt, now), _dry)
        better = f" {_day(nxt, now.date()).removeprefix('on ').capitalize()} looks better: dry for {len(later)} hours from {_clock(later[0][0])}." if len(later) >= 5 else ""
        return f"I wouldn't {said}: {why}.{better}"

    return Instant(_ask(siris, datetime(on.year, on.month, on.day) + timedelta(days=1)), say)


def _good(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now, span = _local(siris), _between(siris, _when_of(m))
    if span is None or span[2] == "tonight":
        return None
    on, said = span[0].date(), span[2]
    asks_when = m.group(0).lower().startswith("when")

    def fine(h: dict[str, Any]) -> bool:
        return _dry(h) and TOO_COLD <= h["temperature_c"] <= TOO_HOT and (h.get("wind_kmh") or 0) < TOO_WINDY

    def say(found: Any) -> str:
        rows = _daylight(found, on, now, span)
        if not rows:
            return f"There's no daylight left {said}."
        good = _best(rows, fine)
        if good:
            temps, uv = _temps(good), max(float(h.get("uv_index") or 0) for _, h in good)
            low, high = round(min(temps)), round(max(temps))
            until = good[-1][0] + timedelta(hours=1)
            lead = "" if asks_when else "Yes. "
            return (f"{lead}{_clock(good[0][0])} to {_clock(until)} is best {said}: dry, {f'{low} to {high}' if low != high else low} °C" + ("." if uv < 3 else f". The UV gets to {round(uv)}, so cover up."))
        worst = {"rain is likely": sum(not _dry(h) for _, h in rows), "it's too hot": sum(h["temperature_c"] > TOO_HOT for _, h in rows), "it's too cold": sum(h["temperature_c"] < TOO_COLD for _, h in rows),
                 "it's too windy": sum((h.get("wind_kmh") or 0) >= TOO_WINDY for _, h in rows)}
        return f"Not really {said}: {max(worst, key=lambda k: worst[k])}."

    return Instant(_ask(siris, datetime(on.year, on.month, on.day)), say)


# ---- hot, cold, windy ----

_WILL_BE = _rx(rf"(?:will it be|is it going to be|is it gonna be|will it get|is it meant to be) (?:a |very |really |too )*(?P<how>hot|warm|cold|cool|chilly|freezing|windy|humid|sunny|nice)(?: day| night)?(?: {_W})?|"
               rf"how (?P<how2>hot|warm|cold|windy) (?:will it|is it going to) (?:get|be) (?P<when2>tonight|overnight|(?:this|tomorrow|{_DAY}) (?:morning|afternoon|evening|night))")
_AT_TIME = _rx(rf"(?:what(?:'s| is|'ll| will)(?: the)? (?:temperature|weather)(?: going to)?(?: be)?(?: like)?|what will it be like|what(?:'s| is) it (?:going to be|gonna be) like|how (?:hot|cold|warm) (?:will it|is it going to) be)(?: (?P<day>{_DAY}))? at (?P<h>\d{{1,2}})(?::(?P<min>\d\d))? ?(?P<half>am|pm)?(?: (?P<day2>{_DAY}))?")


def _will_be(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    how, when = (m.group("how") or m.group("how2")).lower(), m.group("when") or m.group("when2")
    span = _between(siris, when)
    if span is None:
        return None
    start, end, said = span
    if re.search("night", said) is None and not re.search("morning|afternoon|evening", said):
        start = max(start, datetime(start.year, start.month, start.day, 7)) if end - start > timedelta(hours=17) else start   # a day is judged by its daytime

    def say(found: Any) -> str:
        rows = _in(_hours(found), start, end)
        temps, plain = _temps(rows), bool(m.group("how2"))
        if how == "windy":
            top = max(rows, key=lambda h: h[1].get("wind_kmh") or 0)
            wind = round(top[1].get("wind_kmh") or 0)
            return f"{'U' if plain else 'Yes: u' if wind >= 30 else 'Not really: u'}p to {wind} km/h around {_clock(top[0])} {said}."
        if how in ("sunny", "nice"):
            clear = sum(bool(re.search("clear", str(h.get("conditions")))) for _, h in rows)
            wet = max(_chance(h) for _, h in rows)
            yes = clear * 2 >= len(rows) and wet < LIKELY and (how == "sunny" or 16 <= max(temps) <= 32)
            return f"{'Yes' if yes else 'Not especially'}: up to {round(max(temps))} °C {said}, {'mostly clear' if clear * 2 >= len(rows) else 'some cloud'}, {wet}% chance of rain."
        if how == "humid":
            raise _Miss
        if how in ("hot", "warm"):
            top = max(rows, key=lambda h: h[1]["temperature_c"])
            yes = top[1]["temperature_c"] >= (28 if how == "hot" else 22)
            return f"{'' if plain else 'Yes: ' if yes else 'Not really: '}{'U' if plain else 'u'}p to {round(top[1]['temperature_c'])} °C around {_clock(top[0])} {said}."
        low = min(rows, key=lambda h: h[1]["temperature_c"])
        yes = low[1]["temperature_c"] < {"cold": 10, "chilly": 14, "cool": 17, "freezing": 3}[how]
        return f"{'' if plain else 'Yes: ' if yes else 'Not really: '}{'D' if plain else 'd'}own to {round(low[1]['temperature_c'])} °C around {_clock(low[0])} {said}."

    return Instant(_ask(siris, end), say)


def _at_time(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now, hour = _local(siris), int(m.group("h"))
    span = _between(siris, m.group("day") or m.group("day2") or "today")
    if span is None or hour > 23:
        return None
    if m.group("half"):
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if m.group("half").lower() == "pm" else 0)
    elif 1 <= hour <= 6 or "night" in span[2] and hour < 12 or span[2] == "today" and hour < 12 and hour <= now.hour:   # "at 7 tomorrow" is the morning
        hour += 12
    on = span[0].date()
    at = datetime(on.year, on.month, on.day, hour)
    if at < now - timedelta(hours=1):
        if m.group("day") or m.group("day2"):
            return None
        at += timedelta(days=1)
    return _then(siris, at, now)


def _then(siris: "SirisAI", at: datetime, now: datetime) -> Instant:
    def say(found: Any) -> str:
        h = _in(_hours(found), at, at + timedelta(hours=1))[0][1]
        wet = f", {_chance(h)}% chance of rain" if _chance(h) >= 20 else ""
        return f"About {round(h['temperature_c'])} °C at {_clock(at)}{_said_day(at, now)}{f', {h_c}' if (h_c := h.get('conditions')) else ''}{wet}."

    return Instant(_ask(siris, at), say)


# ---- the week, yesterday, the sun ----

_MOST = _rx(r"(?:what(?:'s| is)|which(?: day)?(?:'s| is)?) (?:going to be )?(?:the )?(?P<how>hottest|warmest|coldest|coolest|wettest|driest|windiest|best)(?: day)?(?: (?:this|of the|in the next) week)?|(?:what|which) day (?:is|will be) (?:going to be )?(?:the )?(?P<how2>hottest|warmest|coldest|coolest|wettest|windiest)(?: (?:this|of the) week)?")
_THAN = _rx(r"(?:is it|is today|will it be|will tomorrow be|is tomorrow)(?: going to be)?(?: any)? (?P<how>colder|cooler|warmer|hotter)(?: (?:today|tomorrow))? than (?P<than>yesterday|today)")
_UV = _rx(r"(?:what(?:'s| is)|how(?:'s| is|'s high is| high is)?)(?: the)? uv(?: (?:index|level|rating))?(?: like)?(?: (?P<when>today|tomorrow|now|right now|outside))*|(?:do i|will i|should i) (?:need|wear|put on|use) (?:any |some )?(?:sunscreen|sunblock|a hat)(?: (?P<when2>today|tomorrow|now))?|how strong is the sun(?: today)?")


def _most(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    how, now = (m.group("how") or m.group("how2")).lower(), _local(siris)
    if not re.search(r"\b(?:day|week)\b", m.group(0), re.I):
        return None
    start = now.replace(minute=0, second=0, microsecond=0)

    def say(found: Any) -> str:
        days: dict[date, list[Hour]] = {}
        for h in _in(_hours(found), start, start + timedelta(days=7)):
            days.setdefault(h[0].date(), []).append(h)
        if now.hour >= 17:
            days.pop(now.date(), None)
        days = {d: r for d, r in days.items() if len(r) >= 5} or days
        high = {d: max(_temps(r)) for d, r in days.items()}
        rain = {d: (max(_chance(h) for _, h in r), sum(h.get("rain_mm") or 0 for _, h in r)) for d, r in days.items()}
        wind = {d: max(float(h.get("wind_kmh") or 0) for _, h in r) for d, r in days.items()}
        if how in ("hottest", "warmest", "coldest", "coolest"):
            on = (max if how in ("hottest", "warmest") else min)(high, key=lambda d: high[d])
            more = f"with a top of {round(high[on])} °C"
        elif how == "windiest":
            on = max(wind, key=lambda d: wind[d])
            more = f"with wind up to {round(wind[on])} km/h"
        elif how == "best":
            on = min(high, key=lambda d: abs(high[d] - 24) + rain[d][0] / 5 + max(0, wind[d] - 25) / 3)
            more = f"with a top of {round(high[on])} °C and {rain[on][0]}% chance of rain"
        else:
            on = (max if how == "wettest" else min)(rain, key=lambda d: (rain[d][1], rain[d][0]))
            if how == "wettest" and rain[on][0] < 20:
                return "None of them: there's hardly any rain forecast in the next week."
            more = f"with {rain[on][0]}% chance of rain" + (f" and about {rain[on][1]:.0f} mm" if rain[on][1] >= 1 else "")
        name = _day(on, now.date()).removeprefix("on ")
        return f"{name[0].upper()}{name[1:]}, {more}."

    return Instant(_ask(siris, now + timedelta(days=6)), say)


def _than(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now, how = _local(siris), m.group("how").lower()
    base = now.date() if m.group("than").lower() == "today" else now.date() - timedelta(days=1)
    other = base + timedelta(days=1)
    if m.group("than").lower() == "yesterday" and "tomorrow" in m.group(0).lower() or m.group("than").lower() == "today" and "tomorrow" not in m.group(0).lower():
        return None

    def say(found: Any) -> str:
        tops = []
        for d in (base, other):
            rows = [h for h in _hours(found) if h[0].date() == d]
            if len(rows) < 12:
                raise _Miss
            tops.append(round(max(_temps(rows))))
        gap, warm = tops[1] - tops[0], how in ("warmer", "hotter")
        then = "today" if other == now.date() else "tomorrow"
        if gap == 0:
            return f"About the same: a top of {tops[1]} °C both days."
        yes = (gap > 0) == warm
        both = f"a top of {tops[1]} °C today and {tops[0]} yesterday" if then == "today" else f"a top of {tops[1]} °C tomorrow and {tops[0]} today"
        return f"{'Yes' if yes else 'No'}, {abs(gap)} degree{'' if abs(gap) == 1 else 's'} {'warmer' if gap > 0 else 'cooler'}: {both}."

    return Instant(_ask(siris, now + timedelta(days=1), past=1), say)


def _uv(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now = _local(siris)
    on = now.date() + timedelta(days=1 if "tomorrow" in m.group(0).lower() else 0)

    def level(uv: float) -> str:
        return "low" if uv < 3 else "moderate" if uv < 6 else "high" if uv < 8 else "very high" if uv < 11 else "extreme"

    def say(found: Any) -> str:
        rows = [h for h in _hours(found) if h[0].date() == on and h[1].get("uv_index") is not None]
        if not rows:
            raise _Miss
        ahead = [h for h in rows if h[0] >= now.replace(minute=0, second=0, microsecond=0)]
        strong = [h for h in ahead if h[1]["uv_index"] >= 3]
        here = round(ahead[0][1]["uv_index"]) if on == now.date() and ahead else None
        start = f"It's {here} now, {level(ahead[0][1]['uv_index'])}. " if here is not None else ""
        need = re.search(r"sunscreen|sunblock|\bhat\b", m.group(0), re.I) is not None
        if not strong:
            return f"{'No. ' if need else ''}{start}{'It stays low for the rest of the day' if on == now.date() else 'It stays low tomorrow'}."
        top = max(strong, key=lambda h: h[1]["uv_index"])
        return (f"{'Yes. ' if need else ''}{start}{'It' if start else 'The UV'} gets to {round(top[1]['uv_index'])}, {level(top[1]['uv_index'])}, around {_clock(top[0])}{_said_day(top[0], now)}. "
                f"Cover up until {_clock(strong[-1][0] + timedelta(hours=1))}." if strong[0][0] <= now else
                f"{'Yes. ' if need else ''}{start}{'It' if start else 'The UV'} gets to {round(top[1]['uv_index'])}, {level(top[1]['uv_index'])}, around {_clock(top[0])}{_said_day(top[0], now)}. "
                f"Cover up from {_clock(strong[0][0])} to {_clock(strong[-1][0] + timedelta(hours=1))}.")

    return Instant(_ask(siris, datetime(on.year, on.month, on.day)), say)


# ---- somewhere else ----

_ELSEWHERE = re.compile(r"^(?:what(?:'s| is|'ll| will) (?:the )?(?:weather|temperature|forecast)(?: going to)?(?: be)?(?: like)?|how(?:'s| is) the weather|how (?:hot|cold|warm) is it|is it (?P<wet>raining)|will it (?P<rain>rain)|what(?:'s| is) it like)"
                        r"(?: (?P<when>today|tomorrow|(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day))? in (?P<place>(?!the\b|my\b|our\b|here\b|there\b|an?\b|\d)[a-z][\w'.\- ]{2,40}?)(?:,? (?P<when2>right now|now|at the moment|today|tomorrow|this week|(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day))?$", re.I)


def _elsewhere(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify, here

    place, when = m.group("place").strip(), (m.group("when") or m.group("when2") or "").lower().removeprefix("on ")
    on = (("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday").index(when) - _local(siris).weekday()) % 7 if when.endswith("day") and when != "today" else 1   # 4.131.0: a day by name
    if here.inside(siris, place) is not None or any(re.search(rf"\b{re.escape(place)}\b", clarify.label(s), re.I) for s in clarify.states(siris)):
        return None   # "how hot is it in Tom's room"

    def say(found: Any) -> str:
        if not isinstance(found, dict) or not found.get("place"):
            return f"I couldn't find a place called {place}."
        now, days = found.get("now") or {}, found.get("days") or []
        ahead = when == "tomorrow" or when.endswith("day") and when != "today"
        if ahead and len(days) <= on:
            return f"The forecast for {found['place']} doesn't reach {when.capitalize()} yet."
        if ahead or m.group("rain"):
            d = days[on] if ahead else days[0]
            chance = d.get("rain_chance_percent") or 0
            if m.group("rain"):
                return f"{'Yes, probably' if chance >= 60 else 'Maybe' if chance >= 30 else 'Unlikely'}: {chance}% chance in {found['place']} {'on ' + when.capitalize() if ahead and when != 'tomorrow' else when or 'today'}."
            return f"{found['place']} {when if when == 'tomorrow' else 'on ' + when.capitalize()}: {d.get('conditions')}, high {round(d['high_c'])} °C, low {round(d['low_c'])}" + (f", {chance}% chance of rain" if chance >= 20 else "") + "."
        if now.get("temperature_c") is None:
            raise _Miss
        if m.group("wet"):
            wet = bool(now.get("precipitation_mm")) or bool(re.search("rain|drizzle|shower|storm", str(now.get("conditions"))))
            return f"{'Yes' if wet else 'No'}, it's {now.get('conditions')} and {round(now['temperature_c'])} °C in {found['place']}."
        top = f" Today's top is {round(days[0]['high_c'])}." if days and days[0].get("high_c") is not None else ""
        return f"It's {round(now['temperature_c'])} °C and {now.get('conditions')} in {found['place']}.{top}"

    return Instant([("weather_elsewhere", {"place": place})], say)


_BRING_IN = _rx(rf"(?:should|do|must) i (?:need to |have to )?(?:bring|get|take) {_WASHING} (?:in|inside|off the line)(?: (?:now|yet|soon))?|(?:should|do) i (?:need to )?bring in {_WASHING}(?: (?:now|yet|soon))?")


def _bring_in(siris: "SirisAI", m: re.Match[str]) -> Instant:
    now = _local(siris)
    start = now.replace(minute=0, second=0, microsecond=0)

    def say(found: Any) -> str:
        rows = _in(_hours(found), start, start + timedelta(hours=14))
        wet = next((h for h in rows if not _dry(h[1])), None)
        if wet is None:
            return "No rush: no rain is forecast for the next 14 hours."
        if wet[0] <= now + timedelta(hours=2):
            return f"Yes, soon: there's a {_chance(wet[1])}% chance of rain {'now' if wet[0] <= now else f'at {_clock(wet[0])}'}."
        return f"Not yet, but have it in by {_clock(wet[0])}{_said_day(wet[0], now)}: {_chance(wet[1])}% chance of rain then."

    return Instant(_ask(siris, start + timedelta(hours=14)), say)


_IN_HOURS = _rx(r"(?:what(?:'s| is|'ll| will)(?: the)? (?:weather|temperature)(?: be)?(?: like)?|how (?:hot|cold|warm) will it be) in (?P<n>an|\d{1,2}|two|three|four) hours?(?: time)?")


def _in_hours(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now, n = _local(siris), m.group("n").lower()
    ahead = {"an": 1, "two": 2, "three": 3, "four": 4}.get(n) or int(n)
    if not 1 <= ahead <= 48:
        return None
    return _then(siris, (now + timedelta(hours=ahead, minutes=30)).replace(minute=0, second=0, microsecond=0), now)


# The same thing said another way.
_SAME = [(re.compile(a, re.I), b) for a, b in (
    (rf"^is it (?=(?:hot|warm|cold|cool|chilly|freezing|windy|sunny|nice) (?:on |this )?(?:tomorrow|tonight|{'|'.join(_DAYS)}))", "will it be "),
    (r"^what(?:'s| is) the (?:overnight (?:low|minimum|temperature)|(?:low|minimum|temperature)(?: for)? (?:tonight|overnight))$", "how cold will it get tonight"),
)]


def same(text: str) -> str:
    for shape, plain in _SAME:
        text = shape.sub(plain, text)
    return text


# 4.108.0: "which day is best for a walk this week?"
_BEST_DAY = _rx(rf"(?:which|what)(?:'s| is)?(?: the)? (?:best )?day(?: this week| of the week)? (?:is |would be |will be )?(?:the )?(?:best |nicest |good )?(?:for|to)(?: go(?: for)?)?(?: an?)? (?P<do>{_DO}|(?:do |hang )?(?:the |my )?washing)(?: outside)?(?: (?:this|in the next) (?:week|few days))?")


def _best_day(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if siris.tools.get("weather_forecast") is None or not re.search(r"best|nicest|good", m.group(0), re.I):
        return None

    def say(found: Any) -> str:
        today = _now(siris).date()
        days = [d for d in (found if isinstance(found, list) else []) if isinstance(d, dict) and d.get("high_c") is not None and str(d.get("date") or "") >= today.isoformat()]
        if len(days) < 2:
            raise _Miss

        def bad(d: dict[str, Any]) -> float:
            """Rain counts most, then how far the day is from 22 degrees."""
            return float(d.get("rain_chance_percent") or 0) + 3 * abs(float(d["high_c"]) - 22)

        def name(d: dict[str, Any]) -> str:
            gap = (date.fromisoformat(d["date"]) - today).days
            return "Today" if gap == 0 else "Tomorrow" if gap == 1 else f"{date.fromisoformat(d['date']):%A}"

        best, then = sorted(days, key=bad)[:2]
        wet = best.get("rain_chance_percent")
        text = f"{name(best)}: {best.get('conditions') or 'no description'}, high {round(best['high_c'])} °C{f', {wet}% chance of rain' if wet else ''}. Then {name(then) if name(then) not in ('Today', 'Tomorrow') else name(then).lower()}, at {round(then['high_c'])} °C."
        return f"None of them look great. The best is {text[0].lower() if name(best) in ('Today', 'Tomorrow') else text[0]}{text[1:]}" if float(wet or 0) >= 60 else text

    return Instant([("weather_forecast", {"days": 7})], say)


SHAPES = [("best day", _BEST_DAY, _best_day), ("bring in", _BRING_IN, _bring_in), ("weather in", _IN_HOURS, _in_hours), ("rain at", _RAIN_AT, _rain_at), ("rain stops", _RAIN_STOP, _rain_stop), ("rain in", _RAIN_IN, _rain_in), ("washing", _HANG, _hang), ("good time", _GOOD, _good), ("weather at", _AT_TIME, _at_time),
          ("will it be", _WILL_BE, _will_be), ("most", _MOST, _most), ("than", _THAN, _than), ("uv", _UV, _uv), ("elsewhere", _ELSEWHERE, _elsewhere)]

__all__ = ["SHAPES", "same"]
