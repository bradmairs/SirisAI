"""How the house was at a time gone by (4.113.0).

"How warm was the office at 6am?", "what was on at 11 last night?", "was the front door open at 3?", "was anyone in the
kitchen overnight?", "what changed in the last hour?". `moment` and `stretch` read the time; Home Assistant's history has
the rest, for as long as it keeps it. The home_then tool gives the same to the model.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import guest
from app.cortex.house_history import FURTHEST_DAYS, _length, _states, _when, _which, _word, client
from app.cortex.instant import Instant, _clock, _day, _join, _now, _rx, _some
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

MOST = 150          # things whose history is read at once
_UNKNOWN = ("unavailable", "unknown", "", "none")
_ON = {"light": ("on",), "switch": ("on",), "fan": ("on",), "media_player": ("playing",), "climate": ("heat", "cool", "heat_cool", "auto", "dry", "fan_only")}
_OPENINGS = {"door", "window", "garage_door", "opening", "garage", "gate"}


# ---- the time ----

_CLOCK = r"(?:midnight|noon|midday|\d{1,2}(?:[:.][0-5]\d)? ?(?:am|pm|a\.m\.|p\.m\.)?(?: ?o'?clock)?)"
_DAYS = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_WHICH_DAY = rf"(?:today|yesterday|last night|this morning|this afternoon|this evening|tonight|in the morning|in the afternoon|in the evening|at night|(?:on |last )?{_DAYS}(?: (?:morning|afternoon|evening|night))?|yesterday (?:morning|afternoon|evening|night))"
_AT = rf"(?:(?:at|around|about) (?P<at@>{_CLOCK})(?: (?P<day@>{_WHICH_DAY}))?|(?P<dayb@>{_WHICH_DAY}) (?:at|around) (?P<atb@>{_CLOCK})|(?P<ago@>an?|\d{{1,3}}|half an|a couple of|a few) (?P<unit@>minutes?|mins?|hours?|hrs?|days?) ago)"
_OVER = rf"(?P<over@>today|this morning|this afternoon|this evening|tonight|last night|overnight|during the night|yesterday(?: (?:morning|afternoon|evening|night))?|(?:on |last )?{_DAYS}(?: (?:morning|afternoon|evening|night))?)"


def at_words(k: str = "") -> str:
    return _AT.replace("@>", f"{k}>")


def over_words(k: str = "") -> str:
    return _OVER.replace("@>", f"{k}>")


_NUM = {"a": 1.0, "an": 1.0, "half an": 0.5, "a couple of": 2.0, "a few": 3.0}
_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_PARTS = {"morning": (5, 12), "afternoon": (12, 18), "evening": (17, 23), "night": (20, 33)}


def _back(at: datetime, by: timedelta) -> datetime:
    """`by` earlier (or later, when it's less than nothing) as time really passes: through a change of clocks too."""
    return (at.astimezone(UTC) - by).astimezone(at.tzinfo)


def _midnight(at: datetime, back: int = 0) -> datetime:
    return (at.replace(hour=12) - timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)


def _back_to(now: datetime, day: str) -> int:
    """How many days ago "tuesday" was: today never counts."""
    return (now.weekday() - _NAMES.index(day)) % 7 or 7


def moment(now: datetime, m: re.Match[str], k: str = "") -> datetime | None:
    """The time `at_words` heard, always in the past; None when it isn't one."""
    got = m.groupdict()
    if got.get(f"ago{k}"):
        n = _NUM.get(got[f"ago{k}"].lower()) or float(got[f"ago{k}"])
        unit = got[f"unit{k}"].lower()
        return now - timedelta(days=n) if unit.startswith("d") else _back(now, timedelta(hours=n) if unit.startswith("h") else timedelta(minutes=n))
    said, day = (got.get(f"at{k}") or got.get(f"atb{k}") or "").lower(), (got.get(f"day{k}") or got.get(f"dayb{k}") or "").lower()
    if not said:
        return None
    if said == "midnight":
        hour, minute, half = 0, 0, "am"
    elif said in ("noon", "midday"):
        hour, minute, half = 12, 0, "pm"
    else:
        c = re.match(r"(\d{1,2})(?:[:.](\d\d))? ?([ap])?", said)
        if c is None or int(c.group(1)) > 23:
            return None
        hour, minute, half = int(c.group(1)), int(c.group(2) or 0), f"{c.group(3)}m" if c.group(3) else ""
    if not half and 1 <= hour <= 12:   # the part of the day says which half
        if "morning" in day:
            half = "am"
        elif "afternoon" in day or "evening" in day:
            half = "pm"
        elif "night" in day:
            half = "pm" if hour >= 6 and hour != 12 else "am"
    if half and hour <= 12:
        hour = hour % 12 + (12 if half == "pm" else 0)
        hours = [hour]
    else:
        hours = [hour] if hour > 12 or hour == 0 else [hour, (hour + 12) % 24]
    named = next((n for n in _NAMES if n in day), None)
    options = []
    for h in hours:
        if named:
            back = _back_to(now, named)
        elif day.startswith("yesterday"):
            back = 1
        elif day == "last night":
            back = 1 if h >= 12 else 0
        elif day:
            back = 0
        else:
            back = 0 if _midnight(now).replace(hour=h, minute=minute) <= now else 1
        at = _midnight(now, back).replace(hour=h, minute=minute)
        if ("night" in day and (named or day.startswith("yesterday"))) and h < 6:
            at = _midnight(now, back - 1).replace(hour=h, minute=minute)
        if at <= now:
            options.append(at)
    return max(options) if options else None


def stretch(now: datetime, said: str) -> tuple[datetime, datetime, str]:
    """(from, to, how to say it) for `over_words`."""
    said = said.lower().strip()
    if said in ("last night", "overnight", "during the night", "yesterday night"):
        return _midnight(now, 1).replace(hour=20), min(now, _midnight(now).replace(hour=7)), "last night"
    if said == "today":
        return _midnight(now), now, "today"
    if said == "yesterday":
        return _midnight(now, 1), _midnight(now), "yesterday"
    if said == "tonight":
        return _midnight(now).replace(hour=17), now, "tonight"
    named = next((n for n in _NAMES if n in said), None)
    back = _back_to(now, named) if named else 1 if said.startswith("yesterday") else 0
    part = next((p for p in _PARTS if said.endswith(p)), None)
    start = _midnight(now, back)
    name = f"on {named.capitalize()}{f' {part}' if part else ''}" if named else said
    if part is None:
        return start, _midnight(now, back - 1), name
    a, b = _PARTS[part]
    return start.replace(hour=a), min(now, _midnight(now, back - 1).replace(hour=b - 24) if b > 24 else start.replace(hour=b)), name


def _said_at(at: datetime, now: datetime) -> str:
    return f"at {_clock(at)}{'' if at.date() == now.date() else ' ' + _day(at.date(), now.date())}"


# ---- the house then ----

def _series(siris: "SirisAI", ids: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, str]]]:
    """Every change between the two, with what each was at the start."""
    out: dict[str, list[tuple[datetime, str]]] = {}
    ha = client(siris)
    for i in range(0, min(len(ids), MOST), 50):
        for entity, points in ha.get_history_many(ids[i:min(i + 50, MOST)], start, end).items():
            kept: list[tuple[datetime, str]] = []
            for at, s in sorted(points, key=lambda p: p[0]):
                if str(s).lower() not in _UNKNOWN and (not kept or kept[-1][1] != s):
                    kept.append((at, str(s)))
            out[entity] = kept
    return out


def _was(points: list[tuple[datetime, str]], at: datetime) -> str | None:
    before = [s for when, s in points if when <= at + timedelta(seconds=1)]
    return before[-1] if before else None


def _switched(siris: "SirisAI", lights: bool = False) -> list[dict[str, Any]]:
    """What can be on: lights, plugs, fans, players, heaters; each room's group of lights left out."""
    from app.cortex import clarify

    rows = [s for s in clarify.states(siris) if s["entity_id"].split(".", 1)[0] in _ON and not (s.get("attributes") or {}).get("entity_category")]
    if lights:
        rows = [s for s in rows if s["entity_id"].startswith("light.") or s["entity_id"].startswith("switch.") and clarify._SWITCHED_LIGHT.search(clarify.label(s))]  # noqa: SLF001
    return clarify.one_each(rows)


def at_time(siris: "SirisAI", at: datetime, room: str = "") -> dict[str, Any]:
    """What was on, open, and how warm it was, at a time."""
    from app.cortex import clarify, here, rooms

    states = clarify.states(siris)
    ids = here.inside(siris, room) if room else None
    if room and ids is None:
        raise ValueError(f"Home Assistant has no room called '{room}'.")
    on = [s for s in _switched(siris) if ids is None or s["entity_id"] in ids]
    doors = [s for s in states if (s["entity_id"].startswith("binary_sensor.") and (s.get("attributes") or {}).get("device_class") in _OPENINGS) and (ids is None or s["entity_id"] in ids)]
    warm = [(n, s) for n, _, s in rooms._temperatures(siris) if s["entity_id"].startswith("sensor.") and (ids is None or s["entity_id"] in ids)]  # noqa: SLF001
    people = [s for s in states if s["entity_id"].startswith("person.")] if ids is None else []
    now = datetime.now(UTC)
    if at < now - timedelta(days=FURTHEST_DAYS) or at > now:
        raise ValueError(f"That has to be within the last {FURTHEST_DAYS} days.")
    seen = _series(siris, [s["entity_id"] for s in (*on, *doors, *people, *(s for _, s in warm))], at - timedelta(minutes=1), min(at + timedelta(seconds=5), now))
    then = {e: _was(points, at) for e, points in seen.items()}
    return {"at": at.isoformat(), "known": any(then.values()), "on": [clarify.label(s) for s in on if then.get(s["entity_id"]) in _ON[s["entity_id"].split(".", 1)[0]]],
            "lights_on": [clarify.label(s) for s in on if s["entity_id"].startswith("light.") and then.get(s["entity_id"]) == "on"],
            "open": [clarify.label(s) for s in doors if then.get(s["entity_id"]) == "on"], "home": [clarify.label(s) for s in people if then.get(s["entity_id"]) == "home"] if any(then.get(s["entity_id"]) for s in people) else None,
            "temperatures": {n: then[s["entity_id"]] for n, s in warm if then.get(s["entity_id"])}}


def changed(siris: "SirisAI", start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Each thing switched, opened, locked, and who came or went between the two, oldest first."""
    from app.cortex import clarify, recap

    rows = {s["entity_id"]: s for s in _switched(siris)}
    rows |= {s["entity_id"]: s for s in clarify.states(siris) if recap._kind(s) in ("person", "lock", "door", "bell", "alarm") or s["entity_id"].startswith("cover.")}  # noqa: SLF001
    out = []
    for entity, points in _series(siris, list(rows), start, end).items():
        domain, name = entity.split(".", 1)[0], clarify.label(rows[entity])
        for (_, was), (at, s) in zip(points, points[1:], strict=False):
            if not start < at <= end:
                continue
            if domain == "person":
                if "home" not in (was, s):
                    continue
                what = "got home" if s == "home" else "left"
            elif domain in ("binary_sensor", "event"):
                kind = recap._kind(rows[entity])  # noqa: SLF001
                if kind != "door" and s == "off":
                    continue
                what = ("opened" if s == "on" else "closed") if kind == "door" else "rang" if kind == "bell" else "went off"
            elif domain in _ON:
                now_on, was_on = s in _ON[domain], was in _ON[domain]
                if now_on == was_on:
                    continue
                what = ("started playing" if now_on else "stopped") if domain == "media_player" else f"went {'on' if now_on else 'off'}"
            elif s in ("open", "closed", "locked", "unlocked"):
                what = {"open": "opened", "closed": "closed"}.get(s, f"was {s}")
            else:
                continue
            out.append({"at": at.isoformat(), "name": name, "entity_id": entity, "what": what})
    return sorted(out, key=lambda r: r["at"])


# ---- from the words ----

_HOW = r"(?:hot|warm|cold|cool|humid)"
_VALUE = _rx(rf"how (?P<how>{_HOW}) was (?:it )?(?:in )?(?:the |my )?(?P<room>[\w' ]+?) (?:{at_words()}|{over_words()})|what (?:was|were) the (?P<what>temperature|temp|humidity) (?:like )?(?:in |of )?(?:the |my )?(?P<room2>[\w' ]+?) (?:{at_words('2')}|{over_words('2')})")


def _value(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    room = (m.group("room") or m.group("room2")).lower()
    k = "" if m.group("room") else "2"
    damp = (m.group("how") or m.group("what") or "").lower().startswith("humid")
    if room in ("it", "outside", "today", "weather", "yesterday"):
        return None
    sensors = [s for s in clarify.states(siris) if s["entity_id"].startswith("sensor.") and (s.get("attributes") or {}).get("device_class") == ("humidity" if damp else "temperature")]
    found = clarify.matching(sensors, f"{room} {'humidity' if damp else 'temperature'}", ("sensor",)) or clarify.matching(sensors, room, ("sensor",))
    if len(found) != 1 or not _asks(siris, "home_history"):
        return None
    entity, now = found[0]["entity_id"], _now(siris)
    unit = (found[0].get("attributes") or {}).get("unit_of_measurement") or ("%" if damp else "°C")
    said_unit = f"{unit}" if unit == "%" else f" {unit}"
    if over := m.group(f"over{k}"):
        start, end, name = stretch(now, over)
        if end.timestamp() <= start.timestamp():
            return None

        def between(got: Any) -> str:
            if "lowest" not in got:
                return f"I have no readings for the {room} {name}. Home Assistant keeps about {FURTHEST_DAYS} days."
            low, high = got["lowest"], got["highest"]
            if low["value"] == high["value"]:
                return f"The {room} was {low['value']:g}{said_unit} {name}."
            return f"The {room} was between {low['value']:g} and {high['value']:g}{said_unit} {name}: warmest {_when(siris, high['at'])}, coolest {_when(siris, low['at'])}." if not damp else f"The {room} was between {low['value']:g} and {high['value']:g}{said_unit} {name}."

        return Instant([("home_history", {"entity_id": entity, "start": start.astimezone(UTC).isoformat(timespec="minutes"), "end": end.astimezone(UTC).isoformat(timespec="seconds")})], between)
    at = moment(now, m, k)
    if at is None:
        return None

    def say(got: Any) -> str:
        if "lowest" not in got:
            return f"I have no reading for the {room} {_said_at(at, now)}. Home Assistant keeps about {FURTHEST_DAYS} days."
        value = got["lowest"]["value"]
        today = float(found[0]["state"]) if re.fullmatch(r"-?[\d.]+", str(found[0].get("state"))) else None
        return f"The {room} was {value:g}{said_unit} {_said_at(at, now)}." + (f" It's {today:g} now." if today is not None and now.timestamp() - at.timestamp() > 1200 else "")

    return Instant([("home_history", {"entity_id": entity, "start": (at.astimezone(UTC) - timedelta(minutes=1)).isoformat(timespec="seconds"), "end": at.astimezone(UTC).isoformat(timespec="seconds")})], say)


_WAS_IT = _rx(rf"(?:was|were) (?:the |my )?(?P<name>[\w' \-]+?) (?P<state>on|off|open|closed|shut|locked|unlocked|home|out|running|playing) {at_words()}")


def _was_it(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    word, now, at = _word(m.group("state")), _now(siris), moment(_now(siris), m)
    thing = _which(siris, m.group("name"), word) if at is not None and not guest.is_on(siris) else None
    if thing is None or at is None:
        return None
    entity = thing["entity_id"]
    you = m.group("name").lower() == "i"
    label = "You" if you else clarify.label(thing) if entity.startswith("person.") else f"The {clarify.label(thing)}"
    were = "were" if you or not entity.startswith("person.") and clarify.is_are(label) == "are" else "was"
    wanted = _states(entity, word)

    def say(got: Any) -> str:
        rows = {s for s, r in got["states"].items() if r.get("minutes") is not None} if got.get("states") else set()
        if not rows:
            return f"I can't see back to {_said_at(at, now).removeprefix('at ')}."
        so = ("yes" in rows) != (word == "out")
        other = {"on": "off", "off": "on", "open": "closed", "closed": "open", "locked": "unlocked", "unlocked": "locked", "home": "out", "out": "home"}[word]
        return f"{'Yes' if so else 'No'}, {label if entity.startswith('person.') and not you else label[0].lower() + label[1:]} {were} {word if so else other} {_said_at(at, now)}."

    return Instant([("home_history", {"entity_id": entity, "start": (at.astimezone(UTC) - timedelta(seconds=30)).isoformat(timespec="seconds"), "end": at.astimezone(UTC).isoformat(timespec="seconds"), "states": wanted})], say)


_ON_THEN = _rx(rf"what (?P<lights>lights )?(?:was|were) (?:still )?(?P<state>on|open|running) (?:in (?:the |my )?(?P<room>[\w' ]+?) )?{at_words()}|what (?:was|were) the house (?:doing|like) {at_words('2')}|(?P<who>who was (?:at )?home) {at_words('3')}")


def _on_then(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now = _now(siris)
    k = "3" if m.group("who") else "" if m.group("state") else "2"
    at = moment(now, m, k)
    if at is None or guest.is_on(siris) or not _asks(siris, "home_then"):
        return None
    room = (m.group("room") or "").strip()

    def say(got: Any) -> str:
        when, where = _said_at(at, now), f" in the {room}" if room else ""
        if not got["known"]:
            return f"I can't see back to {when.removeprefix('at ')}. Home Assistant keeps about {FURTHEST_DAYS} days."
        if k == "3" and got["home"] is None:
            return f"I can't tell who was home {when}."
        if k == "3":
            return f"{_join(got['home'])} {'was' if len(got['home']) == 1 else 'were'} home {when}." if got["home"] else f"Nobody was home {when}."
        lit = got["lights_on"] if m.group("lights") else got["on"]
        if k == "" and m.group("state").lower() == "open":
            return f"{_some(got['open'], 8)}{where}, {when}." if got["open"] else f"Nothing was open{where} {when}, that I can tell."
        main = f"On{where} {when}: {_some(lit, 10)}." if lit else f"{'No lights were' if m.group('lights') else 'Nothing was'} on{where} {when}."
        if k == "2":
            warm = [f"{n} {float(v):g}" for n, v in got["temperatures"].items()]
            main += (f" Open: {_some(got['open'], 5)}." if got["open"] else "") + (f" Home: {_join(got['home'])}." if got["home"] else " Nobody was home." if got.get("home") is not None else "") + (f" Temperatures: {_some(warm, 6)}." if warm else "")
        return main

    return Instant([("home_then", {"at": at.isoformat(timespec="seconds"), **({"room": room} if room else {})})], say)


_CHANGED = _rx(rf"what(?:'s| has|)? (?:changed|happened|gone on|been going on)(?: (?:in|around) the house| at home)? (?:(?P<near>{at_words()})|(?:in|over|during) the (?:last|past) (?P<n>\d{{1,3}} |half |couple of |few )?(?P<units>minutes?|mins?|hours?|hrs?)|since (?P<since>{_CLOCK}))(?: (?:in|around) the house| at home)?")


def _what_changed(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    now = _now(siris)
    if guest.is_on(siris) or not _asks(siris, "home_then"):
        return None
    if m.group("near"):
        at = moment(now, m)
        if at is None:
            return None
        start, end = _back(at, timedelta(minutes=10)), min(now, _back(at, -timedelta(minutes=20)), key=datetime.timestamp)
        said = f"around {_said_at(at, now).removeprefix('at ')}"
    elif m.group("since"):
        c = re.fullmatch(rf"at (?P<at>{_CLOCK})(?P<day>)?", f"at {m.group('since')}", re.I)
        start_ = moment(now, c) if c else None
        if start_ is None:
            return None
        start, end, said = start_, now, f"since {_said_at(start_, now).removeprefix('at ')}"
    else:
        n = (m.group("n") or "1").strip().lower()
        many = {"half": 0.5, "couple of": 2.0, "few": 3.0}.get(n) or float(n if n.isdigit() else 1)
        length = timedelta(hours=many) if m.group("units").lower().startswith("h") else timedelta(minutes=many)
        start, end, said = _back(now, length), now, f"in the last {_length(length.total_seconds() / 60).removeprefix('1 ') if many == 1 else _length(length.total_seconds() / 60)}"

    def say(got: Any) -> str:
        rows = got["changed"]
        if not rows:
            return f"Nothing I can see {said}: nothing switched or opened, and nobody came or went."
        by: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by.setdefault(r["name"], []).append(r)
        lines = []
        for name, found in sorted(by.items(), key=lambda b: b[1][-1]["at"])[-8:]:
            last = found[-1]
            lines.append(f"{name} {last['what']} {_when(siris, last['at'])}" + (f" (it changed {len(found)} times)" if len(found) > 2 else ""))
        more = len(by) - len(lines)
        return f"{said[0].upper()}{said[1:]}: {'; '.join(lines)}{f'; and {more} more before that' if more > 0 else ''}."

    return Instant([("home_then", {"start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds")})], say)


_THROUGH = _rx(rf"(?:what|which) lights (?:were|stayed|got left|were left) on (?:all )?{over_words()}|(?:were|did) (?:any|the) lights (?:left |stay )?on (?:all )?{over_words('2')}|did (?:i|we) leave (?:any|the) lights on {over_words('3')}")


def _through(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """The lights that were on, and for how long. Overnight is from eleven: before that they're just on."""
    now = _now(siris)
    if guest.is_on(siris) or not _asks(siris, "home_then"):
        return None
    start, end, said = stretch(now, next(m.group(f"over{k}") for k in ("", "2", "3") if m.group(f"over{k}")))
    if said == "last night":
        start, end, said = _midnight(now, 1).replace(hour=23), min(now, _midnight(now).replace(hour=6)), "between 11 pm and 6 am"
    if end.timestamp() <= start.timestamp():
        return None

    def say(got: Any) -> str:
        rows = [r for r in got["lights"] if r["minutes"] >= 5]
        if not rows:
            return f"No lights were on for more than a few minutes {said}."
        return f"{said[0].upper()}{said[1:]}: {_some([r['name'] + ' (' + ('all of it' if r['all'] else _length(r['minutes'])) + ')' for r in rows], 8)}."

    return Instant([("home_then", {"start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"), "what": "lights"})], say)


def lights_through(siris: "SirisAI", start: datetime, end: datetime) -> list[dict[str, Any]]:
    """How long each light was on between the two, longest first."""
    from app.cortex import clarify

    rows = {s["entity_id"]: clarify.label(s) for s in _switched(siris, lights=True)}
    out = []
    for entity, points in _series(siris, list(rows), start, end).items():
        spent = sum(((points[i + 1][0] if i + 1 < len(points) else end) - max(at, start)).total_seconds() / 60 for i, (at, s) in enumerate(points) if s == "on" and at < end)
        if spent >= 1:
            out.append({"name": rows[entity], "entity_id": entity, "minutes": round(spent), "all": spent >= (end - start).total_seconds() / 60 - 2})
    return sorted(out, key=lambda r: -int(str(r["minutes"])))


# ---- someone in a room, before now ----

_SOMEONE = _rx(rf"(?:was|has) (?:there )?(?:anyone|anybody|someone|somebody) (?:been )?in (?:the |my )?(?P<room>[\w' ]+?) (?:{at_words()}|{over_words()})|was (?:there )?(?:any )?(?:motion|movement) in (?:the |my )?(?P<room2>[\w' ]+?) (?:{at_words('2')}|{over_words('2')})")
_LAST_IN = _rx(r"when (?:was|did) (?:the )?(?:last (?:motion|movement|activity) in|(?:anyone|anybody|someone|somebody) (?:last (?:in|use|go in(?:to)?)|in)) (?:the |my )?(?P<room>[\w' ]+?)(?: last)?|(?:how long|since when) has (?:the |my )?(?P<room2>[\w' ]+?) been (?:empty|unused|unoccupied|quiet)|how long since (?:anyone|someone|anybody) (?:was|has been) in (?:the |my )?(?P<room3>[\w' ]+?)")


def _sensors_in(siris: "SirisAI", room: str) -> list[str] | None:
    from app.cortex import clarify, here, spaces

    ids = here.inside(siris, room)
    return None if ids is None else [s["entity_id"] for s in spaces._senses(clarify.states(siris)) if s["entity_id"] in ids]  # noqa: SLF001


def _someone(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    k = "" if m.group("room") else "2"
    room, now = (m.group("room") or m.group("room2")).strip(), _now(siris)
    ids = None if guest.is_on(siris) or not _asks(siris, "home_then") else _sensors_in(siris, room)
    if ids is None:
        return None
    if not ids:
        return Instant([], lambda: f"I can't tell: there's no motion or presence sensor in the {room}.")
    if over := m.group(f"over{k}"):
        start, end, said = stretch(now, over)
    else:
        at = moment(now, m, k)
        if at is None:
            return None
        start, end, said = _back(at, timedelta(minutes=10)), min(now, _back(at, -timedelta(minutes=10)), key=datetime.timestamp), f"around {_said_at(at, now).removeprefix('at ')}"
    if end.timestamp() <= start.timestamp():
        return None

    def say(got: Any) -> str:
        seen = got["movement"]
        if not seen["known"]:
            return f"I have no readings from the {room} {said}."
        if not seen["times"]:
            return f"No, nothing moved in the {room} {said}."
        first, last = seen["first"], seen["last"]
        if seen["times"] == 1 or not over:
            return f"Yes, there was movement in the {room} {_when(siris, first)}."
        return f"Yes: movement in the {room} {seen['times']} times {said}, first {_when(siris, first)} and last {_when(siris, last)}."

    return Instant([("home_then", {"room": room, "start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"), "what": "movement"})], say)


def movement(siris: "SirisAI", room: str, start: datetime, end: datetime) -> dict[str, Any]:
    """How often someone was noticed in a room, and when first and last. Within five minutes of each other is once."""
    ids = _sensors_in(siris, room)
    if ids is None:
        raise ValueError(f"Home Assistant has no room called '{room}'.")
    seen, known = [], False
    for points in _series(siris, ids, start, end).values():
        known = known or bool(points)
        seen += [max(at, start) for i, (at, s) in enumerate(points) if s == "on" and (points[i + 1][0] if i + 1 < len(points) else end) >= start]
    times: list[datetime] = []
    last = None
    for at in sorted(seen):
        if last is None or at - last > timedelta(minutes=5):
            times.append(at)
        last = at
    return {"known": known, "times": len(times), "first": times[0].isoformat() if times else None, "last": last.isoformat() if last else None}


def _last_in(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify, here, spaces

    room = (m.group("room") or m.group("room2") or m.group("room3")).strip()
    if guest.is_on(siris) or not _asks(siris, "home_assistant_list_entities") or (ids := here.inside(siris, room)) is None:
        return None
    now = datetime.now(UTC)
    at = spaces.last_there(clarify.states(siris), ids, now)
    if at is None:
        return Instant([], lambda: f"I can't tell: there's no motion or presence sensor in the {room}.")
    if now - at < timedelta(minutes=2):
        return Instant([], lambda: f"There's someone in the {room} now.")
    return Instant([], lambda: f"The last movement in the {room} was {_when(siris, at.isoformat())}, {_length((now - at).total_seconds() / 60)} ago.")


SHAPES = [("back then", _VALUE, _value), ("was it", _WAS_IT, _was_it), ("on then", _ON_THEN, _on_then), ("lights through", _THROUGH, _through), ("what changed", _CHANGED, _what_changed), ("someone in", _SOMEONE, _someone), ("last in", _LAST_IN, _last_in)]

__all__ = ["SHAPES", "at_time", "changed", "lights_through", "moment", "movement", "stretch"]
