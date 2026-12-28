"""What the house has been doing (4.94.0).

"When did the front door last open?", "how long has the heater been on?", "how cold did the bedroom get last night?",
"what time did Sam get home?", "did I leave the heater on?". Home Assistant keeps every change, but as hundreds of rows a
small model can't add up. `look` works them out here; the model gets the answers through the home_history tool, and the
everyday ways of asking are read and worded without it.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex.instant import Instant, _clock, _day, _join, _Miss, _now, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI

FURTHEST_DAYS = 10   # Home Assistant forgets after this, unless it's been told otherwise
_UNKNOWN = {"", "none", "unavailable", "unknown"}
_OFF = {"off", "closed", "not_home", "idle", "standby", "locked", "paused"}


def client(siris: "SirisAI") -> Any:
    found = getattr(siris.tools.get("home_assistant_get_state"), "_client", None)
    if found is None:
        raise RuntimeError("Home Assistant isn't set up.")
    return found


def look(ha: Any, entity_id: str, start: datetime, end: datetime, states: list[str] | None = None) -> dict[str, Any]:
    """What `entity_id` did between the two. For a thing with states: when it last went to each, how often, and how long it was in
    each (`states`: count these as one, e.g. every way a heater can be on). For a number: the lowest and highest, and when."""
    now = ha.get_state_or_none(entity_id)
    if now is None:
        raise ValueError(f"There's nothing called '{entity_id}' in Home Assistant.")
    raw = sorted(ha.get_history_many([entity_id], start, end).get(entity_id, []), key=lambda p: p[0])
    points = [(at, s) for at, s in raw if str(s).lower() not in _UNKNOWN]
    out: dict[str, Any] = {"entity_id": entity_id, "name": (now.get("attributes") or {}).get("friendly_name") or entity_id, "now": now.get("state"),
                           "from": start.isoformat(), "to": end.isoformat()}
    numbers = []
    for at, s in points:
        try:
            numbers.append((at, float(s)))
        except ValueError:
            break
    if points and len(numbers) == len(points):
        low, high = min(numbers, key=lambda p: p[1]), max(numbers, key=lambda p: p[1])
        return out | {"unit": (now.get("attributes") or {}).get("unit_of_measurement"), "lowest": {"value": low[1], "at": max(low[0], start).isoformat()},
                      "highest": {"value": high[1], "at": max(high[0], start).isoformat()}}
    # Through being unavailable, it's still what it was: Home Assistant restarting isn't the door opening.
    changes: list[tuple[datetime, str]] = []
    for at, s in points:
        s = "yes" if states and s in states else s if not states else "no"
        if not changes or changes[-1][1] != s:
            changes.append((at, s))
    done: dict[str, dict[str, Any]] = {}
    for i, (at, s) in enumerate(changes):
        until = changes[i + 1][0] if i + 1 < len(changes) else end
        row = done.setdefault(s, {"times": 0, "minutes": 0.0, "last": None})
        row["minutes"] += max(0.0, (until - max(at, start)).total_seconds() / 60)
        if at > start and i:   # the first is only what it was already doing
            row["times"] += 1
            row["last"] = at.isoformat()
    for row in done.values():
        row["minutes"] = round(row["minutes"])
    # Since when it's been as it is: None when that's from before `start`.
    return out | {"states": done, "since": changes[-1][0].isoformat() if len(changes) > 1 else None}


# ---- from the words ----

_PERIOD = r"(?P<period>today|so far today|this morning|last night|overnight|yesterday|this week|in the last week|in the past week)"
_ON = r"(?:on|open|closed|shut|off|locked|unlocked|running|playing)"
_LEFT = _rx(rf"(?:did (?:i|we) leave|have (?:i|we) left) (?:the |my )?(?P<name>.+?) (?P<state>on|open|unlocked|running)|(?:is|are) (?:the |my )?(?P<name2>.+?) still (?P<state2>{_ON})")
_LAST = _rx(r"when (?:did (?:the |my )?(?P<name>.+?) last (?P<did>open|close|shut|turn on|turn off|go on|go off|come on|run|unlock|lock)|was (?:the |my )?(?P<name2>.+?) last (?P<did2>opened|closed|shut|on|off|used|unlocked|locked|running|turned on|turned off|open))"
            r"|(?:when|what time) did (?:the |my )?(?P<name3>.+?) (?P<did3>open|close|shut|turn on|turn off|go on|go off|come on|unlock|lock)")
_CAME = _rx(r"(?:when|what time) did (?P<who>i|[a-z][a-z'\-]+) (?:last )?(?P<how>(?:get|come|arrive|got) (?:back )?(?:home|in|back)|arrive|leave(?: home| the house)?|go out)(?: (?:today|last night|yesterday|this morning))?")
_LONG = _rx(rf"how long (?:has|have) (?:the |my )?(?P<name>.+?) been (?P<state>{_ON}|home|at home|out|gone|away)")
_TOTAL = _rx(rf"how (?P<much>long|many times|often) (?:was|were|has|have|did) (?:the |my )?(?P<name>.+?)(?: been)? (?P<state>on|open|opened|running|playing|open(?:ed)?|turn(?:ed)? on|come on|run) {_PERIOD}")
_DID_IT = _rx(rf"(?P<much>did) (?:the |my )?(?P<name>.+?) (?P<state>open|turn on|come on|run|go on) {_PERIOD}")   # 4.105.2
_EXTREME = _rx(rf"how (?P<how>hot|warm|cold|cool|high|low|humid) did (?:it get in )?(?:the |my )?(?P<room>.+?)(?: get| go)? {_PERIOD}"
               rf"|(?:what(?:'s| was| is) the|how) (?P<how3>coldest|warmest|hottest|lowest|highest|cold|hot|warm|low|high) (?:did )?it (?:got|get|was|went|go) (?:{_PERIOD.replace('<period>', '<period3>')} in (?:the |my )?(?P<room3>[\w' ]+?)|in (?:the |my )?(?P<room4>[\w' ]+?) {_PERIOD.replace('<period>', '<period4>')})"
               rf"|what(?:'s| was| is) the (?P<how2>hottest|warmest|highest|coldest|coolest|lowest|maximum|minimum|max|min)(?: temperature)?(?: (?:it got )?in)? (?:the |my )?(?P<room2>.+?) {_PERIOD.replace('<period>', '<period2>')}")

_KINDS = {"on": ("light", "switch", "fan", "media_player", "climate", "input_boolean"), "open": ("cover", "binary_sensor"), "locked": ("lock",)}


def _span(siris: "SirisAI", period: str) -> tuple[datetime, datetime, str]:
    """(from, to, how to say it)."""
    now = _now(siris)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = (midnight - timedelta(hours=2)).replace(hour=0)   # through a change of clocks
    period = period.lower()
    if period in ("last night", "overnight"):
        return yesterday.replace(hour=20), min(now, midnight.replace(hour=9)), "last night"
    if period == "yesterday":
        return yesterday, midnight, "yesterday"
    if period == "this morning":
        return midnight.replace(hour=5), min(now, midnight.replace(hour=12)), "this morning"
    if "week" in period:
        return now - timedelta(days=7), now, "in the last week"
    return midnight, now, "today"


def _word(said: str) -> str:
    said = said.lower()
    if said in ("home", "at home"):
        return "home"
    if said in ("out", "gone", "away"):
        return "out"
    if "unlock" in said:
        return "unlocked"
    if "lock" in said:
        return "locked"
    if said.startswith("open"):
        return "open"
    if said.startswith(("clos", "shut")):
        return "closed"
    return "off" if re.search(r"\boff$", said) else "on"


def _which(siris: "SirisAI", name: str, word: str) -> dict[str, Any] | None:
    from app.cortex import clarify, instant
    from app.hub import homewatch

    states = clarify.states(siris)
    if word in ("home", "out"):
        everyone = [s for s in states if s["entity_id"].startswith("person.")]
        if name.lower() == "i":
            return homewatch.me(siris, everyone)
        people = [s for s in everyone if name.lower() in (clarify.label(s).lower(), clarify.label(s).lower().split()[0])]
        return people[0] if len(people) == 1 else None
    kind = "on" if word in ("on", "off") else "open" if word in ("open", "closed") else "locked"
    if kind == "on" and re.fullmatch(r"(?:tv|telly|television)", name.strip(), re.I):   # 4.105.2: not the lights behind it
        sets = [s for s in clarify.matching(states, "tv", ("media_player",)) if s["entity_id"].startswith("media_player.")]
        return sets[0] if len(sets) == 1 else None
    found = (clarify.aircon(states, name) if kind == "on" else []) or clarify.matching(states, name, _KINDS[kind])
    if len(found) > 1 and re.search(r"\bheat(?:er|ing)$", name, re.I) and "water" not in name.lower():   # 4.113.0: not the hot water
        dry = [s for s in found if not re.search(r"\bwater\b", f"{clarify.label(s)} {s['entity_id'].replace('_', ' ')}", re.I)]
        found = dry or found
    if kind == "open":
        found = [s for s in found if not s["entity_id"].startswith("binary_sensor.") or (s.get("attributes") or {}).get("device_class") in instant._OPENINGS]  # noqa: SLF001
    return found[0] if len(found) == 1 else None


def _states(entity: str, word: str) -> list[str]:
    """Home Assistant's own words for it."""
    domain = entity.split(".", 1)[0]
    if domain == "binary_sensor":
        return ["on"] if word == "open" else ["off"]
    if domain == "media_player":
        return ["playing"] if word == "on" else ["off", "idle", "standby", "paused", "on"]
    if domain == "climate":
        return ["heat", "cool", "heat_cool", "auto", "dry", "fan_only"] if word == "on" else ["off"]
    if domain == "person":
        return ["home"]
    return [word]


def _when(siris: "SirisAI", iso: str) -> str:
    at, now = datetime.fromisoformat(iso).astimezone(clock.get_zone(siris.settings.timezone)), _now(siris)
    days = (now.date() - at.date()).days
    return f"{'' if days == 0 else _day(at.date(), now.date()) + ' '}at {_clock(at)}"


def _length(minutes: float) -> str:
    n = round(minutes)
    if n < 1:
        return "less than a minute"
    if n < 60:
        return f"{n} minute{'s' if n != 1 else ''}"
    if n >= 48 * 60:
        return f"{n // 1440} days"
    h, m = divmod(n, 60)
    return f"{h} hour{'s' if h != 1 else ''}" + (f" {m} min" if m else "")


def _call(entity: str, start: datetime, end: datetime, states: list[str] | None = None) -> tuple[str, dict[str, Any]]:
    return "home_history", {"entity_id": entity, "start": start.astimezone(UTC).isoformat(timespec="minutes"), "end": end.astimezone(UTC).isoformat(timespec="seconds"),
                            **({"states": states} if states else {})}


_NOW_WORDS = {"on": "on", "off": "off", "open": "open", "closed": "closed", "locked": "locked", "unlocked": "unlocked"}
_OPPOSITE = {"on": "off", "off": "on", "open": "closed", "closed": "open", "locked": "unlocked", "unlocked": "locked"}


def _left(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Did I leave the heater on?": yes or no, since when, and an offer to turn it off."""
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan, _allowed

    word = _word(m.group("state") or m.group("state2"))
    thing = _which(siris, m.group("name") or m.group("name2"), word)
    if thing is None:
        return None
    entity, label = thing["entity_id"], clarify.label(thing)
    are = clarify.is_are(label)
    now = _now(siris)
    wanted = _states(entity, word)
    seen: dict[str, bool] = {}

    def say(found: Any) -> str:
        found = found if isinstance(found, dict) and found.get("now") else {"now": thing["state"]}   # 4.107.0: no history kept, but how it is now is known
        state = str(found["now"])
        if state.lower() in _UNKNOWN:
            return f"I can't tell: the {label} {'aren' if are == 'are' else 'isn'}'t responding."
        so = state in wanted or (word == "off" and state in _OFF)
        seen["so"] = so
        since = f", since {_when(siris, found['since']).removeprefix('at ')}" if so and found.get("since") else ""
        return f"Yes, the {label} {are} {'still ' if m.group('state2') else ''}{word}{since}." if so else f"No, the {label} {are} {_OPPOSITE[word]}."

    def offer() -> tuple[list[Any], str]:
        if not seen.get("so") or word != "on":
            return [], ""
        domain = entity.split(".", 1)[0]
        step = QuickPlan("home_assistant_media_control", {"player": entity, "action": "off"}, f"Done, the {label} {are} off.") if domain == "media_player" else \
            QuickPlan("home_assistant_call_service", {"domain": domain, "service": "turn_off", "entity_id": entity}, f"Done, the {label} {are} off.")
        hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
        return ([step], f"Shall I turn {'them' if are == 'are' else 'it'} off?") if _allowed(siris, step, hidden) else ([], "")

    return Instant([_call(entity, now - timedelta(days=2), now, wanted)], say, optional=True, offer=offer)


_DID = {"on": "came on", "off": "went off", "open": "opened", "closed": "closed", "locked": "was locked", "unlocked": "was unlocked"}


def _last(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    name, did = next((m.group(f"name{n}"), m.group(f"did{n}")) for n in ("", "2", "3") if m.group(f"name{n}"))
    word = _word(did)
    thing = _which(siris, name, word)
    if thing is None:
        return None
    entity, label, now = thing["entity_id"], clarify.label(thing), _now(siris)
    did_ = _DID[word].replace("was ", "were ") if clarify.is_are(label) == "are" else _DID[word]

    def say(found: Any) -> str:
        row = found["states"].get("yes") or {}
        if row.get("last"):
            tail = f", and {'they are' if clarify.is_are(label) == 'are' else 'it is'} {word} now" if str(found["now"]) in _states(entity, word) and word in ("on", "open", "unlocked") else ""
            return f"The {label} last {did_} {_when(siris, row['last'])}{tail}."
        if row.get("minutes"):
            return f"The {label} {clarify.is_are(label).replace('is', 'has').replace('are', 'have')} been {word} for at least {FURTHEST_DAYS} days."
        return f"Not in the last {FURTHEST_DAYS} days, which is as far back as I can see."

    return Instant([_call(entity, now - timedelta(days=FURTHEST_DAYS), now, _states(entity, word))], say)


def _came(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    word = "out" if re.match(r"leave|go out", m.group("how"), re.I) else "home"
    thing = _which(siris, m.group("who"), word)
    if thing is None:
        return None
    name, now = "You" if m.group("who").lower() == "i" else clarify.label(thing), _now(siris)

    def say(found: Any) -> str:
        row = found["states"].get("yes" if word == "home" else "no") or {}
        if row.get("last"):
            return f"{name} {'got home' if word == 'home' else 'left'} {_when(siris, row['last'])}."
        return f"I can't see {name.replace('You', 'you')} {'getting home' if word == 'home' else 'leaving'} in the last {FURTHEST_DAYS} days."

    return Instant([_call(thing["entity_id"], now - timedelta(days=FURTHEST_DAYS), now, ["home"])], say)


def _long(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    word = _word(m.group("state"))
    thing = _which(siris, m.group("name"), word)
    if thing is None:
        return None
    entity, label, now = thing["entity_id"], clarify.label(thing), _now(siris)
    person = word in ("home", "out")
    who = label if person else f"The {label}"
    has = "have" if not person and clarify.is_are(label) == "are" else "has"

    def say(found: Any) -> str:
        state = str(found["now"])
        if state.lower() in _UNKNOWN:
            raise _Miss
        so = (state != "home") if word == "out" else state in _states(entity, word) or (word == "off" and state in _OFF)
        if not so:
            other = ("home" if word == "out" else "out") if person else _OPPOSITE[word]
            return f"{who} {'is' if has == 'has' else 'are'} {other} at the moment."
        if not found.get("since"):
            return f"{who} {has} been {word} for at least {FURTHEST_DAYS} days."
        since = datetime.fromisoformat(found["since"])
        return f"{who} {has} been {word} for {_length((now - since).total_seconds() / 60)}, since {_when(siris, found['since']).removeprefix('at ')}."

    return Instant([_call(entity, now - timedelta(days=FURTHEST_DAYS), now, _states(entity, word))], say)


def _total(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    word = _word(m.group("state"))
    thing = _which(siris, m.group("name"), word)
    if thing is None:
        return None
    start, end, said = _span(siris, m.group("period"))
    label, count = clarify.label(thing), m.group("much").lower() != "long"
    were = "were" if clarify.is_are(label) == "are" else "was"

    def say(found: Any) -> str:
        row = found["states"].get("yes") or {}
        if not found["states"]:
            raise _Miss
        if not row.get("minutes") and not row.get("times"):
            return f"The {label} {were}n't {word} at all {said}."
        if count:
            n = row.get("times") or 0
            verb = {"on": "came on", "open": "opened"}[word]
            return f"The {label} {verb} {'once' if n == 1 else 'twice' if n == 2 else f'{n} times'} {said}." if n else f"The {label} {were} already {word}, and didn't change {said}."
        return f"The {label} {were} {word} for {_length(row['minutes'])} {said}."

    return Instant([_call(thing["entity_id"], start, end, _states(thing["entity_id"], word))], say)


def _extreme(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    room, how = next(m.group(g) for g in ("room", "room2", "room3", "room4") if m.group(g)).lower(), next(m.group(g) for g in ("how", "how2", "how3") if m.group(g)).lower()
    if room in ("it", "outside", "today"):
        return None
    start, end, said = _span(siris, next(m.group(g) for g in ("period", "period2", "period3", "period4") if m.group(g)))
    humid = how == "humid" or "humidity" in room
    sensors = [s for s in clarify.states(siris) if (s.get("attributes") or {}).get("device_class") == ("humidity" if humid else "temperature")]
    bare = re.sub(r" (?:temperature|humidity)$", "", room)
    found = clarify.matching(sensors, f"{bare} {'humidity' if humid else 'temperature'}", ("sensor",)) or clarify.matching(sensors, bare, ("sensor",))
    if len(found) != 1:
        return None
    low = how.startswith(("cold", "cool", "low", "min"))

    def say(got: Any) -> str:
        best = got["lowest" if low else "highest"]
        return f"The {bare} got {'down' if low else 'up'} to {best['value']:g}{got.get('unit') or '°'} {said}, at {_when(siris, best['at']).split('at ')[-1]}."

    return Instant([_call(found[0]["entity_id"], start, end)], say)


# ---- a room ----

_ROOM_TEMPLATE = ("{% set ns = namespace(d={}) %}{% for a in areas() %}{% set ns.d = dict(ns.d, **{area_name(a): area_entities(a)}) %}{% endfor %}{{ ns.d | to_json }}")
_ROOMS_KEY, _ROOMS_KEEP = "home:rooms", timedelta(hours=1)
_IN_ROOM = _rx(r"what(?:'s| is)(?: still| left)? on (?:in (?:the |my )?)?(?P<room>(?<=in )[\w' ]+?|(?<=in the )[\w' ]+?|(?<=in my )[\w' ]+?|upstairs|downstairs)|is anything(?: still| left)? on in (?:the |my )?(?P<room2>[\w' ]+?)")
_ROOM_OFF = _rx(r"(?:turn|switch) (?:off )?everything(?: off)? in (?:the |my )?(?P<room>[\w' ]+?)(?: off)?|(?:turn|switch) (?:the |my )?(?P<room2>[\w' ]+?) off completely|everything off in (?:the |my )?(?P<room3>[\w' ]+?)|(?:turn|switch) (?:off )?everything (?:off )?(?P<room4>downstairs|upstairs)(?: off)?|everything (?P<room5>downstairs|upstairs) off")


def rooms(siris: "SirisAI", now: datetime | None = None) -> dict[str, list[str]]:
    """{room: entities}, as set in Home Assistant; kept for an hour."""
    import json

    now = now or datetime.now(UTC)
    kept = siris.state.get(_ROOMS_KEY) or {}
    if kept.get("at") and now - datetime.fromisoformat(kept["at"]) < _ROOMS_KEEP:
        return dict(kept["rooms"])
    try:
        found = json.loads(client(siris).render_template(_ROOM_TEMPLATE))
        found = {str(k): [str(e) for e in v] for k, v in found.items() if isinstance(v, list)}
    except Exception:  # noqa: BLE001 - an older Home Assistant, or it's away: the names do
        return dict(kept.get("rooms") or {})
    siris.state.set(_ROOMS_KEY, {"at": now.isoformat(), "rooms": found})
    return found


def in_room(siris: "SirisAI", room: str) -> list[dict[str, Any]]:
    """What's in it: by the room set in Home Assistant, or by its name when it isn't in any."""
    from app.cortex import clarify

    words = [w for w in room.lower().split() if w != "room"]
    states = clarify.states(siris)
    placed = rooms(siris)
    named = [ids for name, ids in placed.items() if [w for w in name.lower().split() if w != "room"] == words]
    inside = {e for ids in named for e in ids}
    if not named and placed:   # 4.111.0: "upstairs" is every room on that floor
        from app.cortex import here

        inside = here.inside(siris, room) or set()
    anywhere = {e for ids in placed.values() for e in ids}
    return [s for s in states if s["entity_id"] in inside or (s["entity_id"] not in anywhere and words and set(words) <= set(re.findall(r"[a-z0-9']+", clarify.label(s).lower())))]


def _on_there(siris: "SirisAI", room: str) -> list[dict[str, Any]] | None:
    from app.cortex import clarify

    inside = in_room(siris, room)
    if not any(s["entity_id"].split(".", 1)[0] in ("light", "media_player", "climate", "fan", "switch") for s in inside):
        return None   # not a room it knows
    return [*clarify.lit(inside), *(s for s in inside if (s["entity_id"].startswith("media_player.") and s["state"] == "playing")
                                    or (s["entity_id"].startswith("fan.") and s["state"] == "on")
                                    or (s["entity_id"].startswith("climate.") and s["state"] not in ("off", "unavailable", "unknown")))]


def _what_is_on(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    room = (m.group("room") or m.group("room2")).lower()
    on = _on_there(siris, room)
    if on is None or siris.tools.get("home_assistant_get_state") is None:
        return None
    names = [f"the {clarify.label(s)}" for s in on]
    if room in ("upstairs", "downstairs"):
        return Instant([], lambda: f"{room.capitalize()}: {_join(names)}." if names else f"Nothing's on {room}.")
    return Instant([], lambda: f"In the {room}: {_join(names)}." if names else f"Nothing's on in the {room}.")


def room_off(siris: "SirisAI", text: str) -> "Any | None":
    """"Turn everything off in the lounge": its lights, fans, heaters and what's playing. Not its other plugs: one may be a fridge."""
    from app.cortex import clarify, later
    from app.cortex.quick import QuickPlan

    m = _ROOM_OFF.match(text)
    if m is None:
        return None
    room = next(g for g in m.groups() if g).lower()
    on = _on_there(siris, room)
    if on is None:
        return None
    if not on:
        return QuickPlan("home_assistant_get_state", {"entity_id": in_room(siris, room)[0]["entity_id"]}, f"Nothing's on {room if room in ('upstairs', 'downstairs') else f'in the {room}'}.")
    steps = []
    for domain in ("light", "switch", "fan", "climate"):
        ids = [s["entity_id"] for s in on if s["entity_id"].startswith(f"{domain}.")]
        if ids:
            steps.append(QuickPlan("home_assistant_call_service", {"domain": domain, "service": "turn_off", "entity_id": ids[0] if len(ids) == 1 else ids}, None))
    steps += [QuickPlan("home_assistant_media_control", {"player": s["entity_id"], "action": "off"}, None) for s in on if s["entity_id"].startswith("media_player.")]
    names = [f"the {clarify.label(s)}" for s in on]
    for s in steps:
        s.reply = "Done."
    return later.Several(steps, f"Done, {_join(names)} {'are' if len(names) > 1 else clarify.is_are(names[0])} off.")


SHAPES = [("left on", _LEFT, _left), ("came home", _CAME, _came), ("last", _LAST, _last), ("how long", _LONG, _long), ("total", _TOTAL, _total), ("total", _DID_IT, _total), ("extreme", _EXTREME, _extreme),
          ("room", _IN_ROOM, _what_is_on)]

__all__ = ["SHAPES", "in_room", "look", "room_off", "rooms"]
