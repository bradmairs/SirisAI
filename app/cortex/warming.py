"""How the heating is doing (4.113.0).

"How long does it take to heat the office?", "when will the office get to 21?", "is the heater doing anything?", "why is
the office so cold?", and "leave the heater on until it's 21". The rate is what the room really did each time its heater
came on in the last ten days (`learned`), so it needs a heater and a temperature sensor set in the same room in Home
Assistant. Without that it says so instead of guessing.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex.back_then import _was
from app.cortex.house_history import FURTHEST_DAYS, _length, _states, _when, client
from app.cortex.instant import Instant, _join, _rx
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several

_UNKNOWN = ("unavailable", "unknown", "", "none")
_WATER = re.compile(r"\b(?:water|hot water|pool|spa|towel|blanket|fish|tank|car|seat)\b", re.I)
_HEATER = re.compile(r"\b(?:heater|heating|radiator|heat pump|fireplace)\b", re.I)
LEAST, LONGEST = timedelta(minutes=15), timedelta(minutes=90)   # of a spell with it on, what counts
USUAL = 21.0
MOST_ON = timedelta(hours=3)   # "until it's 21", and it never gets there


def heaters(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What heats a room: a heater on a plug, or a heater or air conditioner of its own; not the hot water."""
    from app.cortex import clarify

    return [s for s in states if (s["entity_id"].startswith("climate.") and "heat" in " ".join(str(x) for x in (s.get("attributes") or {}).get("hvac_modes") or ["heat"])
                                  or s["entity_id"].startswith(("switch.", "fan.", "input_boolean.")) and _HEATER.search(clarify.label(s))) and not _WATER.search(clarify.label(s)) and s.get("state") not in _UNKNOWN]


def setup(siris: "SirisAI", room: str | None = None, heater: str | None = None) -> dict[str, Any] | None:
    """{room, sensor, heater, degrees} for a room, or for a heater; None when they aren't set in one room."""
    from app.cortex import clarify, house_history, rooms

    states = clarify.states(siris)
    warm = {s["entity_id"]: (n, v) for n, v, s in rooms._temperatures(siris)}  # noqa: SLF001
    every = {h["entity_id"]: h for h in heaters(states)}
    fits = []
    for name, ids in house_history.rooms(siris).items():
        if room and _plain(name) != _plain(room) or heater and heater not in ids:
            continue
        mine, sensors = [every[e] for e in ids if e in every], sorted((e for e in ids if e in warm), key=lambda e: not e.startswith("sensor."))
        if heater:
            mine = [h for h in mine if h["entity_id"] == heater]
        if len(mine) == 1 and sensors:
            fits.append({"room": name, "sensor": sensors[0], "heater": mine[0]["entity_id"], "called": clarify.label(mine[0]), "on": mine[0]["state"] in _states(mine[0]["entity_id"], "on"), "state": mine[0]["state"],
                         "degrees": warm[sensors[0]][1], "target": (mine[0].get("attributes") or {}).get("temperature")})
    return fits[0] if len(fits) == 1 else None


def _plain(name: str) -> str:
    return " ".join(w for w in name.lower().split() if w not in ("the", "my", "room"))


def _points(siris: "SirisAI", ids: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, str]]]:
    return {e: sorted(((at, str(s)) for at, s in rows if str(s).lower() not in _UNKNOWN), key=lambda p: p[0]) for e, rows in client(siris).get_history_many(ids, start, end).items()}


def _degrees(points: list[tuple[datetime, str]], at: datetime) -> float | None:
    found = _was(points, at)
    try:
        return float(found) if found is not None else None
    except ValueError:
        return None


def spells(points: list[tuple[datetime, str]], on: list[str], end: datetime) -> list[tuple[datetime, datetime]]:
    """Each time it was on, from when to when."""
    out: list[tuple[datetime, datetime]] = []
    began = None
    for at, s in points:
        if s in on and began is None:
            began = at
        elif s not in on and began is not None:
            out.append((began, at))
            began = None
    return [*out, (began, end)] if began is not None else out


def learned(siris: "SirisAI", place: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """{rate: degrees an hour with the heater on, times: how many spells that's from, since, gained}: `since` and `gained`
    are for the spell going on now. A climate's sensor on the heater itself has no history of its own, so no rate."""
    now = now or datetime.now(UTC)
    if not place["sensor"].startswith("sensor."):
        return {"rate": None, "times": 0, "since": None, "gained": None}
    seen = _points(siris, [place["heater"], place["sensor"]], now - timedelta(days=FURTHEST_DAYS), now)
    warm = seen.get(place["sensor"], [])
    rates, since, gained = [], None, None
    on = ["heat", "heat_cool", "auto"] if place["heater"].startswith("climate.") else _states(place["heater"], "on")
    for a, b in spells(seen.get(place["heater"], []), on, now):
        if b == now:
            since = a
            first = _degrees(warm, a)
            gained = round(place["degrees"] - first, 1) if first is not None else None
        stop = min(b, a + LONGEST)
        first, last = _degrees(warm, a), _degrees(warm, stop)
        if stop - a >= LEAST and first is not None and last is not None:
            rates.append((last - first) / ((stop - a).total_seconds() / 3600))
    return {"rate": round(median(rates), 2) if len(rates) >= 2 else None, "times": len(rates), "since": since.isoformat() if since else None, "gained": gained}


def _minutes(rate: float, gap: float) -> int:
    n = gap / rate * 60
    return max(5, round(n / 5) * 5)


# ---- from the words ----

_DEG = r"(?P<{0}>\d{{1,2}}(?:\.\d)?) ?(?:°|degrees?|deg|c\b)?(?: ?c(?:elsius)?)?"
_R = r"(?:the |my )?(?P<{0}>[\w' ]+?)"
_TAKES = _rx(rf"how (?:long|much time) (?:does|will|would|do) (?:it|the heater|the heating) take to (?:heat|warm)(?: up)? {_R.format('r')}(?: up)?(?: to {_DEG.format('t')})?|how (?:quickly|fast) does {_R.format('r2')} (?:heat|warm)(?: up)?"
             rf"|(?:how long (?:until|till|before)|when will) {_R.format('r3')} (?:(?:is|be|gets?(?: up)? to|reach(?:es)?|hits?) {_DEG.format('t3')}|(?:warms? up|heats? up|be warm|is warm|gets? warm))"
             rf"|(?:is it worth heating|when should i (?:start heating|heat|turn on the heater in)) {_R.format('r4')}(?: (?:before|now|yet).*)?")
_WORKING = _rx(r"(?:is|are) (?P<n>(?:the |my )?(?:[\w']+ ){0,2}?(?:heater|heating|radiator|heat pump)) (?:actually |even )?(?:working|doing anything|helping|heating|making (?:a|any) difference|warming (?:it|the room|the \w+)(?: up)?)(?: properly| yet)?|(?:is|are) (?:the |my )?(?P<r>[\w' ]+?) (?:warming up|heating up|getting warmer)(?: yet)?")
_WHY = _rx(r"why(?:'s| is) (?:it (?:so |this |still )?(?P<how>cold|freezing|chilly|cool|hot|warm|boiling|stuffy) in (?:the |my )?(?P<r>[\w' ]+?)|(?:the |my )?(?P<r2>[\w' ]+?) (?:so |this |still |always |getting (?:so )?)*(?P<how2>cold|colder|freezing|chilly|cool|hot|hotter|warm|boiling))(?: (?:today|tonight|now|right now|this morning))?")


def _takes(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import here

    room = next(m.group(g) for g in ("r", "r2", "r3", "r4") if m.group(g)).strip()
    if guest.is_on(siris) or not _asks(siris, "home_warmth") or here.inside(siris, room) is None:
        return None
    asked = float(m.group("t") or m.group("t3") or 0) or None
    place = setup(siris, room)
    if place is None:
        return Instant([], lambda: _not_set(siris, room))

    def say(got: Any) -> str:
        goal = asked or got.get("target") or USUAL
        gap, rate = float(goal) - got["degrees"], got["rate"]
        is_now = f"It's {got['degrees']:g} °C in the {room}"
        if gap <= 0.2:
            return f"{is_now}, so it's already there."
        if rate is None:
            return f"I can't say yet: I've only seen {'one long spell' if got['times'] == 1 else 'no long spells'} with the {got['heater']} on in the last {FURTHEST_DAYS} days, and need two. {is_now} now."
        if rate < 0.3:
            return f"{is_now}. The {got['heater']} hasn't warmed it noticeably the last {got['times']} times, so I can't see it reaching {goal:g}."
        takes = _length(_minutes(rate, gap))
        basis = f"It gains about {rate:g}° an hour with the {got['heater']} on, going by the last {got['times']} times."
        if got["on"]:
            return f"In about {takes}: {is_now[0].lower()}{is_now[1:]} and heading for {goal:g}. {basis}"
        return f"About {takes} to get to {goal:g}, once the {got['heater']} is on: {is_now[0].lower()}{is_now[1:]}. {basis}"

    return Instant([("home_warmth", {"room": place["room"]})], say, offer=lambda: _offer(siris, place) if asked and not place["on"] and place["degrees"] < asked - 0.2 else ([], ""))


def _offer(siris: "SirisAI", place: dict[str, Any]) -> tuple[list[Any], str]:
    from app.cortex.quick import QuickPlan, _allowed

    if place["heater"].startswith("climate."):
        return [], ""
    step = QuickPlan("home_assistant_call_service", {"domain": place["heater"].split(".", 1)[0], "service": "turn_on", "entity_id": place["heater"]}, f"Done, the {place['called']} is on.")
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    return ([step], f"Shall I turn the {place['called']} on?") if _allowed(siris, step, hidden) else ([], "")


def _not_set(siris: "SirisAI", room: str) -> str:
    from app.cortex import clarify, here, rooms

    ids = here.inside(siris, room) or set()
    warm = [s for _, _, s in rooms._temperatures(siris) if s["entity_id"] in ids]  # noqa: SLF001
    hot = [h for h in heaters(clarify.states(siris)) if h["entity_id"] in ids]
    if len(hot) > 1:
        return f"There's more than one heater in the {room}, so I can't tell which did the warming."
    missing = _join([x for x, there in (("a temperature sensor", warm), ("a heater", hot)) if not there])
    if not warm and not hot:
        return f"I can't tell: Home Assistant has neither a heater nor a temperature sensor set in the {room}. Put them in that room there and I'll work it out."
    return f"I can't tell: Home Assistant has no {missing.removeprefix('a ')} set in the {room}. Put it in that room there and I'll work it out."


def _working(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    if guest.is_on(siris) or not _asks(siris, "home_warmth"):
        return None
    if m.group("r"):
        place = setup(siris, m.group("r"))
    else:
        every = heaters(clarify.states(siris))
        named = clarify.matching(every, m.group("n"), ("climate", "switch", "fan", "input_boolean")) or every
        on = [h for h in named if h["state"] in _states(h["entity_id"], "on")]
        pick = named if len(named) == 1 else on if len(on) == 1 else []
        place = setup(siris, heater=pick[0]["entity_id"]) if pick else None
        if place is None and pick:
            label, is_on = clarify.label(pick[0]), pick[0]["state"] in _states(pick[0]["entity_id"], "on")
            return Instant([], lambda: f"The {label} is {'on, but I can' + chr(39) + 't tell if it' + chr(39) + 's warming anything: in Home Assistant, put it in the same room as a temperature sensor' if is_on else 'off'}.")
    if place is None:
        return None

    def say(got: Any) -> str:
        room, heater = place["room"], got["heater"]
        if not got["on"]:
            return f"The {heater} is off. It's {got['degrees']:g} °C in the {room}."
        if not got.get("since") or got.get("gained") is None:
            return f"The {heater} is on and it's {got['degrees']:g} °C in the {room}, but I can't see how that's changed."
        since = datetime.fromisoformat(got["since"])
        ran = datetime.now(UTC) - since
        so_far = f"on since {_when(siris, got['since']).removeprefix('at ')}, and the {room} has gone from {got['degrees'] - got['gained']:g} to {got['degrees']:g} °C"
        if ran < timedelta(minutes=15):
            return f"Too soon to tell: it's {so_far}."
        if got["gained"] >= 0.4:
            return f"Yes: it's {so_far}."
        usual = f" It usually gains {got['rate']:g}° an hour, so something's different: a door or window open, or it's switched off at the heater itself." if (got.get("rate") or 0) >= 0.5 else ""
        return f"It doesn't look like it: it's {so_far}.{usual}"

    return Instant([("home_warmth", {"room": place["room"]})], say)


def _why(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import here

    room, how = (m.group("r") or m.group("r2")).strip(), (m.group("how") or m.group("how2")).lower()
    if guest.is_on(siris) or not _asks(siris, "home_warmth"):
        return None
    house = _plain(room) in ("house", "home", "it", "place") and room.lower() != "it"
    if not house and here.inside(siris, room) is None:
        return None
    return Instant([("home_warmth", {} if house else {"room": room})], lambda got: reasons(siris, got, "house" if house else room, how.startswith(("cold", "freez", "chill", "cool"))))


def reasons(siris: "SirisAI", got: dict[str, Any], room: str, cold: bool) -> str:
    """Why it's cold or hot, from `about`: only what's measured, the likeliest first."""
    if got.get("degrees") is None:
        return f"I can't tell: Home Assistant has no temperature sensor in the {room}."
    here_, outside, others = got["degrees"], got.get("outside"), got.get("others")
    parts = []
    if got.get("open"):
        shut = outside is not None and (outside < here_ if cold else outside > here_)
        names = [f"the {o['name']}" for o in got["open"][:3]]
        parts.append(f"{_join(names)} {'is' if len(names) == 1 else 'are'} open" + (f", and it's {outside:g} outside" if shut else ""))
    if cold and got.get("heater"):
        if not got["on"]:
            parts.append(f"the {got['heater']} is off" + (f" (since {_when(siris, got['off_since']).removeprefix('at ')})" if got.get("off_since") else ""))
        elif got.get("gained") is not None and got["gained"] < 0.4 and got.get("since") and datetime.now(UTC) - datetime.fromisoformat(got["since"]) > timedelta(minutes=20):
            parts.append(f"the {got['heater']} is on but the room isn't warming")
        else:
            parts.append(f"the {got['heater']} has only been on since {_when(siris, got['since']).removeprefix('at ')}" if got.get("since") else f"the {got['heater']} is on")
    elif not cold and got.get("heater") and got["on"] and got.get("state") != "cool":
        parts.append(f"the {got['heater']} is on")
    if outside is not None and not any("outside" in p for p in parts) and (outside < here_ - 2 if cold else outside > here_ - 1):
        parts.append(f"it's {outside:g} outside")
    if got.get("change") is not None and (got["change"] <= -1 if cold else got["change"] >= 1):
        parts.append(f"it's {'dropped' if cold else 'gained'} {abs(got['change']):g}° in the last three hours")
    lead = f"It's {here_:g} °C in the {room}"
    if others is not None:
        gap = round(here_ - others, 1)
        lead += f", {abs(gap):g}° {'cooler' if gap < 0 else 'warmer'} than the other rooms" if abs(gap) >= 0.5 else ", about the same as the other rooms"
    if (cold and here_ >= 21) or (not cold and here_ <= 22):
        lead += f", so it isn't really {'cold' if cold else 'hot'}"
    if not parts:
        return f"{lead}. Nothing I can see explains it: no window is open that I can tell."
    said = "; ".join(parts)
    return f"{lead}. {said[0].upper()}{said[1:]}."


def about(siris: "SirisAI", room: str = "", now: datetime | None = None) -> dict[str, Any]:
    """Everything known about a room's warmth (or the whole house's), for the tool."""
    from app.cortex import clarify, here, rooms

    now = now or datetime.now(UTC)
    states = clarify.states(siris)
    warm = [(n, v, s) for n, v, s in rooms._temperatures(siris)]  # noqa: SLF001
    ids = here.inside(siris, room) if room else {s["entity_id"] for s in states}
    if ids is None:
        raise ValueError(f"Home Assistant has no room called '{room}'.")
    mine = [(n, v, s) for n, v, s in warm if s["entity_id"] in ids]
    rest = [v for _, v, s in warm if s["entity_id"] not in ids]
    out: dict[str, Any] = {"room": room or "house", "degrees": round(sum(v for _, v, _ in mine) / len(mine), 1) if mine else None, "others": round(sum(rest) / len(rest), 1) if rest else None, "heater": None, "on": False}
    sky = next((s for s in states if s["entity_id"].startswith("weather.") and (s.get("attributes") or {}).get("temperature") is not None), None)
    out["outside"] = float(sky["attributes"]["temperature"]) if sky else None
    out["open"] = [{"name": clarify.label(s), "since": s.get("last_changed")} for s in states if s["entity_id"] in ids and s["entity_id"].startswith("binary_sensor.") and s.get("state") == "on"
                   and (s.get("attributes") or {}).get("device_class") in ("window", "door", "opening", "garage_door")]
    sensor = next((s["entity_id"] for _, _, s in mine if s["entity_id"].startswith("sensor.")), None)
    if room and sensor:
        before = _degrees(_points(siris, [sensor], now - timedelta(hours=3), now).get(sensor, []), now - timedelta(hours=2, minutes=55))
        out["change"] = round(out["degrees"] - before, 1) if before is not None else None
    place = setup(siris, room) if room else None
    if place:
        out |= {"heater": place["called"], "on": place["on"], "state": place["state"], "target": place["target"], **learned(siris, place, now)}
        own = next(s for s in states if s["entity_id"] == place["heater"])
        out["off_since"] = own.get("last_changed") if not place["on"] else None
    elif room and len(one := [h for h in heaters(states) if h["entity_id"] in ids]) == 1:
        out |= {"heater": clarify.label(one[0]), "on": one[0]["state"] in _states(one[0]["entity_id"], "on"), "state": one[0]["state"]}
    return out


# ---- on until it's warm enough ----

_UNTIL = re.compile(rf"^(?:(?:turn|switch|leave|keep|run|put) (?:on )?(?P<h>(?:the |my )?(?:[\w']+ ){{0,2}}?(?:heater|heating|radiator)) ?(?:on|running)?|(?:heat|warm)(?: up)? (?:the |my )?(?P<r0>[\w' ]+?)) (?:until|till|to) (?:(?:it(?:'s| is| gets to| reaches| hits)|(?:the |my )?(?P<r>[\w' ]+?) (?:is|gets to|reaches|hits)) )?(?:at )?{_DEG.format('t')}$", re.I)


def command(siris: "SirisAI", text: str) -> "Several | Any | None":
    """"Leave the heater on until the office is 21": on now, off at 21, and off after three hours if it never gets there."""
    from app.cortex import clarify, later
    from app.cortex.quick import QuickPlan

    m = _UNTIL.match(text)
    if m is None or not _asks(siris, "when_happens", "do_later", "home_assistant_call_service") or not 10 <= (goal := float(m.group("t"))) <= 28:
        return None
    room, states = m.group("r") or m.group("r0"), clarify.states(siris)
    if m.group("h") and re.search(r"\bturn |\bswitch ", text, re.I) and not re.search(r"\bon\b", text, re.I):
        return None
    named = [h for h in heaters(states) if not h["entity_id"].startswith("climate.")]
    if m.group("h"):
        named = clarify.matching(named, m.group("h"), ("switch", "fan", "input_boolean"))
    place = setup(siris, room, named[0]["entity_id"] if len(named) == 1 and m.group("h") else None)
    if place is None or place["heater"].startswith("climate.") or (m.group("h") and place["heater"] not in {h["entity_id"] for h in named}):
        return None
    label, where, domain = place["called"], place["room"], place["heater"].split(".", 1)[0]
    if place["degrees"] >= goal:
        return QuickPlan("home_assistant_get_state", {"entity_id": place["sensor"]}, f"It's already {place['degrees']:g} °C in the {where}, so I've left the {label} {'on' if place['on'] else 'off'}.")
    off = {"domain": domain, "service": "turn_off", "entity_id": place["heater"]}
    at = datetime.now(UTC) + MOST_ON
    test = {"entities": [place["sensor"]], "above": goal} | ({"attribute": "current_temperature"} if place["sensor"].startswith("climate.") else {})
    steps = [] if place["on"] else [QuickPlan("home_assistant_call_service", {**off, "service": "turn_on"}, f"Done, the {label} is on.")]
    steps += [QuickPlan("when_happens", {**test, "when": f"the {where} gets to {goal:g}°", "do": [{"tool": "home_assistant_call_service", "arguments": off}], "what": f"turn off the {label}"}, None),
              QuickPlan("do_later", {"tool_name": "home_assistant_call_service", "arguments": off, "at": at.isoformat(), "what": f"turn off the {label}, warm enough or not"}, None)]
    return later.Several(steps, f"{'Okay' if place['on'] else f'Done, the {label} is on'}. It goes off when the {where} gets to {goal:g}°, or in {_length(MOST_ON.total_seconds() / 60)} if it hasn't by then. It's {place['degrees']:g} now.")


SHAPES = [("heating time", _TAKES, _takes), ("heater working", _WORKING, _working), ("why this warm", _WHY, _why)]

__all__ = ["SHAPES", "about", "command", "learned", "reasons", "setup"]
