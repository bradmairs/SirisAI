"""The air in the house, the plug a thing is on, and people, without the model (4.108.0).

"Which room is the warmest?", "is it warmer inside or outside?", "should I open the windows?", "how much power is the
dryer using?", "which automations ran today?", "what do you know about Jo?", "what is Jo allergic to?", "what notes did I
make today?", and "pause for 5 minutes" and "sleep timer 30 minutes" for what's playing.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from statistics import mean
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _count, _Miss, _now, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

_NOW = r"(?: (?:right now|now|at the moment|today))?"
_ROOM = re.compile(r"\b(?:fridge|freezer|oven|cpu|gpu|server|nas|disk|drive|battery|water|pool|spa|tank|outside|outdoors?|weather|feels|dew|target|set ?point|processor|chip|device|router|solar|inverter|roof|phone|board|plug|socket|outlet|switch|dimmer|bulb|tv|television|hub|bridge|camera|motor|relay|charger|car|kettle|dishwasher|washer|dryer|washing|boiler|probe|chamber|nozzle|bed temp(?:erature)?)\b", re.I)
_TAIL = re.compile(r"(?: (?:temperature|temp|sensor|climate|thermostat|air|humidity|current))+$", re.I)


def _temperatures(siris: "SirisAI", kind: str = "temperature") -> list[tuple[str, float, dict[str, Any]]]:
    """(room, value, its state): one each, a sensor before a heater, and nothing that isn't a room."""
    from app.cortex import clarify, house_history

    out: dict[str, tuple[str, float, dict[str, Any]]] = {}
    placed: dict[str, list[tuple[bool, float, dict[str, Any]]]] = {}   # NEXT_VERSION: by the room Home Assistant has it in
    where = {e: room for room, ids in house_history.rooms(siris).items() for e in ids}
    for s in clarify.states(siris):
        more, domain = s.get("attributes") or {}, s["entity_id"].split(".", 1)[0]
        value = s.get("state") if domain == "sensor" and more.get("device_class") == kind else more.get("current_temperature" if kind == "temperature" else "current_humidity") if domain == "climate" else None
        try:
            n = float(value)   # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if kind == "temperature" and str(more.get("unit_of_measurement") or "").upper().endswith("F"):
            n = (n - 32) * 5 / 9
        name = _TAIL.sub("", clarify.label(s)).strip()
        if not name or _ROOM.search(clarify.label(s)) or _ROOM.search(s["entity_id"].replace("_", " ")) or kind == "temperature" and not 2 <= n <= 50:
            continue
        if (room := where.get(s["entity_id"])) and not _ROOM.search(room):
            placed.setdefault(room, []).append((domain == "sensor", n, s))
        if name.lower() not in out or domain == "sensor":
            out[name.lower()] = (name, n, s)
    if len(placed) < 2:
        return list(out.values())
    # One figure for each room, and nothing that isn't in one: "Aqara T1" and "Hallway Motion" aren't rooms.
    rooms = []
    for room, found in placed.items():
        sensors = sorted((f for f in found if f[0]), key=lambda f: f[1]) or found
        middle = sensors[(len(sensors) - 1) // 2]
        rooms.append((room, middle[1], middle[2]))
    return rooms


_WARMEST = _rx(rf"(?:which|what)(?:'s| is)?(?: the)? (?:room )?(?:is )?(?:the )?(?P<how>warmest|hottest|coldest|coolest|most humid|dampest|driest)(?: room)?(?: (?:in the house|inside|at home))?{_NOW}")
_AVERAGE = _rx(rf"what(?:'s| is) the (?:average |mean )?temperature (?:in|of|across|around|throughout) the (?:whole )?house{_NOW}|how (?:hot|warm|cold) is (?:it in )?(?:every|each) room{_NOW}|what(?:'s| is) the temperature in (?:every|each) room{_NOW}|what are the (?:room )?temperatures{_NOW}")
_INOUT = _rx(rf"is it (?P<how>warmer|hotter|colder|cooler) (?P<a>inside|outside|in|out)(?:doors)?(?: (?:or|than) (?:inside|outside|in|out)(?:doors)?)?{_NOW}|(?P<open>(?:should|can|shall) (?:i|we) (?:open|close|shut) (?:the |some |all the )?(?:windows?|doors?|house up|house)(?: up)?|is it worth opening (?:the |some )?windows?|is it (?:cool|warm) enough to open the windows){_NOW}")


def _warmest(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    how = m.group("how").lower()
    damp = how in ("most humid", "dampest", "driest")
    if not damp and not re.search(r"\broom\b|house|inside|home", m.group(0), re.I):
        return None   # the warmest day
    rooms = _temperatures(siris, "humidity" if damp else "temperature")
    if len(rooms) < 2:
        return None
    unit = "%" if damp else " °C"
    rooms.sort(key=lambda r: r[1], reverse=how in ("warmest", "hottest", "most humid", "dampest"))
    (a, x, _), (b, y, _) = rooms[0], rooms[1]
    return Instant([], lambda: f"The {a}, at {x:g}{unit}. " + (f"The {b} is the same." if x == y else f"Then the {b}, at {y:g}{unit}."))


_COMPARE = _rx(rf"(?:is (?:it |the |my )?(?P<how>warmer|hotter|colder|cooler) in the (?P<a>[\w' ]+?) (?:or|than)(?: in)?(?: the)? (?P<b>[\w' ]+?)|is the (?P<a2>[\w' ]+?) (?P<how2>warmer|hotter|colder|cooler) than the (?P<b2>[\w' ]+?)"
               rf"|(?:what(?:'s| is) the (?:temperature )?difference between|compare) the (?P<a3>[\w' ]+?) and (?:the )?(?P<b3>[\w' ]+?) temperatures?|(?:how much|how many degrees) (?P<how4>warmer|hotter|colder|cooler) is the (?P<a4>[\w' ]+?) than the (?P<b4>[\w' ]+?)){_NOW}")


def _compare(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Is the bedroom warmer than the lounge?" (4.112.0)."""
    got = {k.rstrip("234"): v.lower() for k, v in m.groupdict().items() if v}
    rooms = {n.lower().removesuffix(" room"): (n, v) for n, v, _ in _temperatures(siris)}
    a, b = (rooms.get(got[k].removesuffix(" room")) for k in ("a", "b"))
    if a is None or b is None or a == b:
        return None
    gap = round(a[1] - b[1], 1)
    both = f"the {a[0]} is {a[1]:g} °C and the {b[0]} {b[1]:g}"
    if abs(gap) < 0.3:
        return Instant([], lambda: f"About the same: {both}.")
    how = got.get("how")
    if how is None or m.group("how4") or re.search(r"\bor\b", m.group(0), re.I):
        hot = how in (None, "warmer", "hotter")
        first = a if (gap > 0) == hot else b
        return Instant([], lambda: f"The {first[0]} is {abs(gap):g} degrees {how or 'warmer'}: {both}.")
    yes = (gap > 0) == (how in ("warmer", "hotter"))
    return Instant([], lambda: f"{'Yes' if yes else 'No'}, by {abs(gap):g} degrees: {both}.")


def _average(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    rooms = sorted(_temperatures(siris), key=lambda r: -r[1])
    if not rooms:
        return None
    listed = _some([f"{n} {v:g}" for n, v, _ in rooms], 8)
    return Instant([], lambda: f"{mean(v for _, v, _ in rooms):.1f} °C on average: {listed}." if len(rooms) > 1 else f"{rooms[0][1]:g} °C, from the {rooms[0][0]}.")


def _in_or_out(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    rooms = _temperatures(siris)
    if not rooms or not _asks(siris, "weather_current"):
        return None
    inside = mean(v for _, v, _ in rooms)

    def say(now: Any) -> str:
        out = now.get("temperature_c")
        if out is None:
            raise _Miss
        gap = float(out) - inside
        both = f"{inside:.0f} °C inside and {float(out):.0f} outside"
        if not m.group("open"):
            if abs(gap) < 1:
                return f"About the same: {both}."
            warmer_out = gap > 0
            asked_out = m.group("a").lower().startswith("out")
            right = (m.group("how").lower() in ("warmer", "hotter")) == (warmer_out == asked_out)
            if re.search(r"\bor\b", m.group(0), re.I):
                return f"It's {'warmer' if warmer_out else 'cooler'} outside: {both}."
            return f"{'Yes' if right else 'No'}: {both}."
        wet, sky = float(now.get("precipitation_mm") or 0), str(now.get("conditions") or "").lower()
        rain = " It's raining, though." if wet or re.search(r"rain|drizzle|shower|storm", sky) else ""
        close = re.match(r"\W*(?:should|can|shall) (?:i|we) (?:close|shut)", m.group(0), re.I) is not None
        if inside >= 23 and gap <= -1:
            good, why = True, "it'll cool the house down"
        elif inside <= 19 and gap >= 1:
            good, why = True, "it'll warm the house up"
        elif 18 <= float(out) <= 25 and abs(gap) < 4:
            good, why = True, "it's mild out"
        else:
            good, why = False, "it would let the heat in" if gap > 0 else "it would let the warmth out"
        return f"{'Yes' if good != close else 'No'}: {why if good else why.replace('it would', "open, they'd") if close else why}. It's {both}.{rain if good else ''}"

    return Instant([("weather_current", {})], say)


# ---- what one thing uses ----

_DRAW = _rx(rf"how (?:much power|much electricity|many watts) (?:is|does) (?:the |my )?(?P<name>[\w' \-]+?) (?:using|use|drawing|draw|pulling){_NOW}")


def _draw(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    name = m.group("name").lower()
    if name in ("house", "home", "place") or not _asks(siris, "home_assistant_get_state"):
        return None
    meters = [s for s in clarify.states(siris) if s["entity_id"].startswith("sensor.") and (s.get("attributes") or {}).get("device_class") == "power"]
    words = set(re.findall(r"\w+", name))
    fits = [s for s in meters if words <= set(re.findall(r"\w+", f"{clarify.label(s)} {s['entity_id'].replace('_', ' ')}".lower()))]
    if len(fits) != 1:
        return Instant([], lambda: f"I can't tell: nothing in Home Assistant measures the {m.group('name')}'s power.") if not fits and meters and clarify.matching(clarify.states(siris), name, ("switch", "light", "climate", "fan", "media_player", "vacuum", "binary_sensor")) else None

    def say(now: Any) -> str:
        try:
            watts = float(now["state"]) * (1000 if str((now.get("attributes") or {}).get("unit_of_measurement") or "W").lower() == "kw" else 1)
        except (TypeError, ValueError):
            return f"The {m.group('name')}'s plug isn't responding."
        return f"The {m.group('name')} is using {watts / 1000:.1f} kW." if watts >= 1000 else f"The {m.group('name')} is using {watts:.0f} W." if watts >= 1 else f"The {m.group('name')} isn't using anything right now."

    return Instant([("home_assistant_get_state", {"entity_id": fits[0]["entity_id"]})], say)


# ---- Home Assistant's own automations ----

_RAN = _rx(r"(?:which|what) automations? (?:have )?(?:ran|run|fired|triggered|gone off)(?: (?P<when>today|last night|overnight|yesterday|lately|recently))?|(?:did|have) any automations? (?:run|fired?|ran|trigger(?:ed)?|gone off)(?: (?P<when2>today|last night|overnight|yesterday|lately|recently))?")
_AUTO_OFF = _rx(r"(?:are|is) (?:there )?any automations? (?:off|disabled|turned off|broken|failing|not working|unavailable)|any automations (?:off|disabled|broken|failing)|(?:which|what) automations? (?:are|is) (?:off|disabled|turned off|broken|failing|not working)")


def _ran(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    every = [s for s in clarify.states(siris) if s["entity_id"].startswith("automation.")]
    if not every:
        return None
    now = _now(siris)
    when = (m.group("when") or m.group("when2") or "today").lower()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = {"today": (midnight, now), "yesterday": (midnight - timedelta(days=1), midnight), "last night": (midnight - timedelta(hours=4), midnight + timedelta(hours=7)),
                  "overnight": (midnight - timedelta(hours=2), midnight + timedelta(hours=7))}.get(when, (now - timedelta(days=2), now))
    if when == "yesterday":
        return None   # only the last time each ran is kept
    ran = []
    for s in every:
        try:
            at = datetime.fromisoformat(str((s.get("attributes") or {}).get("last_triggered")).replace("Z", "+00:00")).astimezone(now.tzinfo)
        except ValueError:
            continue
        if start <= at <= end:
            ran.append((at, clarify.label(s)))
    ran.sort(reverse=True)
    said = "in the last two days" if when in ("lately", "recently") else when
    if not ran:
        return Instant([], lambda: f"None of the {len(every)} in Home Assistant {'have run' if said != 'last night' else 'ran'} {said}.")
    return Instant([], lambda: f"{_count(len(ran), 'automation')} {said}: {_some([f'{n} at {_clock(at)}' for at, n in ran], 6)}. That's the last time each one ran.")


def _auto_off(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    every = [s for s in clarify.states(siris) if s["entity_id"].startswith("automation.")]
    if not every:
        return None
    off, broken = ([clarify.label(s) for s in every if s.get("state") == state] for state in ("off", "unavailable"))
    parts = [f"{_some(broken, 5)} can't run: something in {'it' if len(broken) == 1 else 'them'} is wrong or missing" if broken else "", f"{_some(off, 6)} {'is' if len(off) == 1 else 'are'} turned off" if off else ""]
    return Instant([], lambda: f"{'. '.join(p for p in parts if p)}." if broken or off else (f"No: all {len(every)} are on." if len(every) > 1 else f"No: {clarify.label(every[0])} is on."))


# ---- people ----

_NAME = r"(?P<{0}>[a-z][a-z'\-]+(?: [a-z][a-z'\-]+)?)"
_ABOUT = _rx(rf"what do you (?:know|remember) about {_NAME.format('n')}|tell me (?:about|what you know about) {_NAME.format('n2')}|what have i told you about {_NAME.format('n3')}")
_FACT = _rx(rf"what(?:'s| is| are| does) {_NAME.format('n')} (?P<rest>allergic to|like|love|hate|drink|eat|do(?: for (?:work|a living))?|into)|what(?:'s| is| are) {_NAME.format('n2')}'s? (?P<rest2>(?:phone |mobile )?number|address|email(?: address)?|favou?rite [\w ]+|shoe size|size|partner|wife|husband|kids|job|coffee(?: order)?|middle name|allerg(?:y|ies))|where does {_NAME.format('n3')} (?P<rest3>live|work)")
_STEMS = {"allergic to": r"allerg", "allergy": r"allerg", "allergies": r"allerg", "like": r"\b(?:like|love|enjoy|fan of|into)", "love": r"\b(?:love|like)", "hate": r"\b(?:hate|dislike|can't stand|doesn't like)", "into": r"\b(?:into|like|love|enjoy)",
          "drink": r"\bdrink|coffee|tea|wine|beer", "eat": r"\beat|food|vegetarian|vegan|coeliac|diet", "number": r"\b(?:number|phone|mobile)\b|\d{6,}", "address": r"\baddress|lives? (?:at|on|in)\b", "email": r"@|\bemail",
          "job": r"\bworks?\b|\bjob\b|\bis an? \w+", "do": r"\bworks?\b|\bjob\b|\bis an? \w+", "live": r"\blives?\b|\baddress\b|\bmoved to\b", "work": r"\bworks?\b"}


def _told(siris: "SirisAI", first: str) -> list[str]:
    return [str(r["content"]).strip().rstrip(".") for r in siris.memory.list_all() if re.search(rf"\b{re.escape(first)}\b", str(r.get("content") or ""), re.I)]


def _about(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import facts

    if not _asks(siris, "recall"):
        return None
    name = (m.group("n") or m.group("n2") or m.group("n3")).strip()
    if facts._person_named(name) is None or not name.split():  # noqa: SLF001
        return None
    person = facts._known(siris, name) if _asks(siris, "people_upcoming") else None  # noqa: SLF001
    known = _told(siris, name.split()[0])
    if person is None and not known or getattr(siris, "second_brain", None) is not None and person is None:
        return None
    parts = []
    if person:
        if person.get("relation"):
            parts.append(f"{person['name']} is your {person['relation']}.")
        if person.get("birthday"):
            on = str(person["birthday"])[-5:]
            parts.append(f"{'Their birthday' if parts else person['name'] + chr(39) + 's birthday'} is {datetime(2000, int(on[:2]), int(on[3:])):%-d %B}.")
        if person.get("notes"):
            parts.append(f"{str(person['notes']).strip().rstrip('.')}.")
    if known:
        parts.append(f"You told me: {_some(known, 6)}.")
    return Instant([("recall", {"query": name})], lambda _f: " ".join(parts)) if parts else None


def _fact(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import facts

    if not _asks(siris, "recall"):
        return None
    name = (m.group("n") or m.group("n2") or m.group("n3")).strip()
    rest = (m.group("rest") or m.group("rest2") or m.group("rest3")).lower()
    if facts._person_named(name) is None:  # noqa: SLF001
        return None
    stem = next((v for k, v in _STEMS.items() if k in rest.split() or rest.startswith(k)), None) or rf"\b{re.escape(rest.split()[-1])}"
    person = facts._known(siris, name) if _asks(siris, "people_upcoming") else None  # noqa: SLF001
    known = [*_told(siris, name.split()[0]), *([str(person["notes"]).strip().rstrip(".")] if person and person.get("notes") else [])]
    fits = [k for k in known if re.search(stem, k, re.I)]
    if not fits:
        return None
    return Instant([("recall", {"query": f"{name} {rest}"})], lambda _f: f"You told me: {_some(fits, 4)}.")


_NOTED = _rx(r"what (?:notes? did i (?:make|take|write)|did i (?:note|ask you to remember|tell you to remember)|have i (?:noted|told you to remember))(?: down)?(?: (?P<when>today|yesterday|this week|lately|recently))?")


def _noted(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "recall"):
        return None
    now, when = _now(siris), (m.group("when") or "this week").lower()
    rows = []
    for r in siris.memory.list_all():
        try:
            at = datetime.fromisoformat(str(r.get("created_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        from datetime import UTC

        days = (now.date() - (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(now.tzinfo).date()).days
        if {"today": days == 0, "yesterday": days == 1}.get(when, days < 7):
            rows.append(str(r["content"]).strip().rstrip("."))
    said = when if when in ("today", "yesterday") else "in the last week"
    if not rows:
        return None   # there may be some in the longer notes
    return Instant([("recall", {"query": rows[0]})], lambda _f: f"{_count(len(rows), 'thing')} {said}: {_some(rows, 6)}.")


# ---- a while for what's playing ----

_LEN = r"(?P<{0}>(?:\d{{1,3}}|an?|half an?|five|ten|fifteen|twenty|thirty|forty[- ]five|sixty) ?-?(?:minutes?|mins?|hours?|hrs?|h|m)(?: and a half)?)"
_SLEEP = re.compile(rf"^(?:(?:set|start|put on)(?: me)? )?(?:a |the )?(?:tv |music )?sleep timer(?: (?:for|of|to))? {_LEN.format('len')}$|^(?:(?:set|start|put on) )?(?:a |the )?{_LEN.format('len2')} sleep timer$"
                    rf"|^(?:stop|pause) (?:the )?(?:music|tv|telly|it|playing) (?:in|after) {_LEN.format('len3')}$", re.I)
_BREAK = re.compile(rf"^pause (?:(?:it|this|that|the (?:tv|music|movie|film|show)) )?for {_LEN.format('len')}$", re.I)
_WORDS = {"five": "5", "ten": "10", "fifteen": "15", "twenty": "20", "thirty": "30", "forty-five": "45", "forty five": "45", "sixty": "60"}


def _span(said: str) -> timedelta | None:
    from app.cortex import jot

    text = re.sub(r"^half an?\b", "half an", said.lower())
    for word, n in _WORDS.items():
        text = re.sub(rf"^{word}\b", n, text)
    text = re.sub(r"^(\d+) ?m$", r"\1 minutes", re.sub(r"^(\d+) ?h$", r"\1 hours", text))
    return jot.length(text)


def command(siris: "SirisAI", text: str) -> "QuickPlan | Several | None":
    from app.cortex import adjust, clarify, jot, later
    from app.cortex.quick import QuickPlan

    m = _SLEEP.match(text) or _BREAK.match(text)
    if m is None or not _asks(siris, "home_assistant_media_control", "do_later"):
        return None
    length = _span(next(v for k, v in m.groupdict().items() if k.startswith("len") and v))
    player = adjust._player(siris, "tv" if re.search(r"\btv\b|telly|movie|film|show", text, re.I) else "", ("playing",))  # noqa: SLF001
    if length is None or player is None or not timedelta(minutes=1) <= length <= timedelta(hours=8):
        return None
    if player.get("state") != "playing":
        return None
    name, now = clarify.label(player), _now(siris)
    at = now + length
    rest = m.re is _BREAK
    what = f"{'play' if rest else 'pause'} the {name}{' again' if rest else ''}"
    wait = QuickPlan("do_later", {"tool_name": "home_assistant_media_control", "arguments": {"player": player["entity_id"], "action": "play" if rest else "pause"}, "at": at.isoformat(), "what": what},
                     f"Okay, I'll {what} at {_clock(at)}.")
    if not rest:
        return wait
    stop = QuickPlan("home_assistant_media_control", {"player": player["entity_id"], "action": "pause"}, f"Paused the {name}.")
    return later.Several([stop, wait], reply=f"Paused. I'll play the {name} again in {jot.spoken(length)}, at {_clock(at)}.")


# ---- blinds and doors, for later ----

_COVER_LATER = _rx(r"(?P<do>(?:open|close|shut|lower|raise) (?:all )?(?:the |my )?(?P<name>[\w'\- ]*?(?:blinds?|curtains?|shades?|shutters?|awnings?|garage(?: door)?|gate))),? (?P<when>(?:at|in|when|if|tomorrow|tonight|after|before|every) ?.*)"
                   r"|(?P<when2>(?:at|in|when|if|tomorrow|tonight|after|every) .+?),? (?P<do2>(?:open|close|shut|lower|raise) (?:all )?(?:the |my )?(?:[\w'\- ]*?(?:blinds?|curtains?|shades?|shutters?|awnings?|garage(?: door)?|gate)))")


def _cover_later(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """These always need an OK, so they can't be left to happen by themselves: said, with what would work."""
    if not _asks(siris, "home_assistant_call_service", "set_reminder"):
        return None
    do, when = m.group("do") or m.group("do2"), (m.group("when") or m.group("when2")).strip()
    if re.match(r"every\b", when, re.I):
        return None   # an automation, which is asked about first
    simple = re.match(r"(?:at \d|in \d|tomorrow|tonight)", when, re.I) is not None
    remind = f" I can remind you, though: say \"remind me to {do} {when}\"." if simple else " Home Assistant can do it by itself: say \"every day at sunset\" and I'll ask before setting it up." if "sunset" in when.lower() or "sunrise" in when.lower() else ""
    return Instant([], lambda: f"I always check with you before opening or closing those, so I can't leave it for later.{remind}")


SHAPES = [("cover later", _COVER_LATER, _cover_later), ("warmest room", _WARMEST, _warmest), ("compare rooms", _COMPARE, _compare), ("house temperature", _AVERAGE, _average), ("in or out", _INOUT, _in_or_out), ("draw", _DRAW, _draw), ("automations ran", _RAN, _ran), ("automations off", _AUTO_OFF, _auto_off),
          ("about", _ABOUT, _about), ("person fact", _FACT, _fact), ("noted", _NOTED, _noted)]

__all__ = ["SHAPES", "command"]
