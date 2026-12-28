"""Which room, and its lights (4.96.0).

"Lights off", "it's too dark in here", "turn off the kitchen lights" when they're called Downlight 1 to 4, "turn off the
lights upstairs", "turn off all the lights except the lamp". Each went to the model, which guessed the room or gave up.
Now the room is the one the voice satellite you're speaking to is in, or the one you name; the lights in it are the ones
Home Assistant has in that area (or floor), as well as the ones named after it. With no room to go by, SirisAI asks.
"""

from __future__ import annotations

import json
import re
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.clarify import Option, Question

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.later import Several
    from app.cortex.quick import QuickPlan

_room: ContextVar[str | None] = ContextVar("siris_room", default=None)
_aloud: ContextVar[bool] = ContextVar("siris_aloud", default=False)
_FLOORS = ("{% set ns = namespace(d={}) %}{% for f in floors() %}{% set ns.d = dict(ns.d, **{floor_name(f): floor_areas(f) | map('area_name') | list}) %}{% endfor %}{{ ns.d | to_json }}")
_FLOORS_KEY, _KEEP = "home:floors", timedelta(hours=1)
_UP = {"upstairs", "first floor", "upper floor", "top floor", "level 1", "second floor", "upper"}
_DOWN = {"downstairs", "ground floor", "ground", "lower floor", "level 0", "main floor", "lower"}
MOST_LIGHTS, MOST_ROOMS = 30, 12

_LAMPS = r"(?:lights?|lamps|lighting)"
_BARE = re.compile(rf"^(?:turn|switch|put) (?P<s>on|off) (?:the |my |our |some )?{_LAMPS}$|^(?:turn|switch|put) (?:the |my |our )?{_LAMPS} (?P<s2>on|off)$|^(?:the )?{_LAMPS} (?P<s3>on|off)$", re.I)
_IN_ROOMS = re.compile(rf"^(?:turn|switch|put) (?P<s>on|off) (?:all )?(?:the )?{_LAMPS} in (?:the )?(?P<a>[\w' ]+?)(?P<rest_all>(?:, | and )(?:the )?(?P<rest>[\w', ]+?))$", re.I)
_DARK = re.compile(r"^(?:it's|it is|this (?:room )?is) (?:(?:too|really|very|so|pretty|getting|a bit|quite|a bit too|way too) )*(?P<how>dark|dim|gloomy|bright)(?: in (?:the |my )?(?P<room>[\w' ]+?))?$|"
                   r"^(?:the )?(?P<room2>[\w' ]+?) is (?:(?:too|really|very|so|a bit|a bit too|way too) )+(?P<how2>dark|dim|gloomy|bright)$|^i can't see(?: (?:anything|a thing))?(?: in (?:the |my )?(?P<room3>[\w' ]+?))?$", re.I)
_BRIGHT = re.compile(r"^(?:make it )?(?:a (?:little )?bit |a little |much )?(?P<way>brighter|dimmer|darker)$", re.I)
_IN_HERE = re.compile(r"\b(?:in here|in this room)\b", re.I)
_THE_LIGHTS = re.compile(r"\b((?:turn|switch|put|dim|brighten|set|make|bring)(?: on| off| up| down)?) (?:the |my |our )?lights\b(?! (?:in (?!here\b|this room\b|(?:\d|an? |half )[\w ]*(?:sec|min|hour))|on the|upstairs|downstairs|outside|everywhere)\b)(?!.*\b(?:except|but|leaves?|goes? out|everyone|nobody|asleep|bed)\b)", re.I)
_HEATER = re.compile(r"^(?:heat(?:er|ers|ing)|ac|a c|air ?con(?:ditioner|ditioning)?)$", re.I)
_EXCEPT = re.compile(r"^(?P<what>.+?),? (?:except|but|apart from|besides|other than|bar)(?: not)?(?: for| in)? (?P<keep>.+)$", re.I)
_ALL_OFF = re.compile(rf"^(?:(?:turn|switch|shut) off )?(?:all |every )?(?:of )?(?:the |my |our )?(?P<room>(?!lights?\b|everything\b)[\w' ]+? )?(?P<kind>{_LAMPS}|everything)(?: in (?:the |my )?(?P<room2>[\w' ]+?))?(?: off)?$", re.I)


def set_room(room: str | None) -> None:
    """The room this turn is spoken in: a satellite says which it's in; nothing else does."""
    _room.set(" ".join(re.sub(r"[_\-]+", " ", room).split()).lower() or None if room else None)


def room() -> str | None:
    return _room.get()


def set_aloud(on: bool) -> None:
    """Whether this turn's answer is spoken, so a long list is given a few at a time (NEXT_VERSION)."""
    _aloud.set(on)


def aloud() -> bool:
    return _aloud.get()


def depends(text: str) -> bool:
    """What this means turns on where it's said (or on what's lit now), so it isn't one to learn."""
    from app.cortex import spoken

    if _room.get() is not None or _IN_HERE.search(text):
        return True
    tidy = spoken.tidy(text)
    return any(shape.match(words) for shape in (_BARE, _DARK, _BRIGHT) for words in (tidy, spoken.command(tidy)))


def fill(text: str) -> str:
    """"Turn everything off in here" -> "... in the lounge", and "turn off the lights at 11" -> "turn off the lounge
    lights at 11", when it's known where here is."""
    where = _room.get()
    if not where:
        return text
    if _IN_HERE.search(text) and _THE_LIGHTS.search(plain := " ".join(_IN_HERE.sub("", text).split())):
        text = plain
    return _THE_LIGHTS.sub(lambda m: f"{m.group(1)} the {where} lights", _IN_HERE.sub(f"in the {where}", text))


# ---- places ----

def _bare(name: str) -> str:
    return " ".join(w for w in re.findall(r"[a-z0-9']+", name.lower()) if w not in ("the", "my", "our", "room"))


def _floors(siris: "SirisAI", now: datetime | None = None) -> dict[str, list[str]]:
    """{floor: rooms}, as set in Home Assistant; kept for an hour."""
    from app.cortex import house_history

    now = now or datetime.now(UTC)
    kept = siris.state.get(_FLOORS_KEY) or {}
    if kept.get("at") and now - datetime.fromisoformat(kept["at"]) < _KEEP:
        return dict(kept["floors"])
    try:
        found = json.loads(house_history.client(siris).render_template(_FLOORS))
        found = {str(k): [str(r) for r in v] for k, v in found.items() if isinstance(v, list)}
    except Exception:  # noqa: BLE001 - an older Home Assistant has no floors
        found = {}
    siris.state.set(_FLOORS_KEY, {"at": now.isoformat(), "floors": found})
    return found


def inside(siris: "SirisAI", name: str) -> set[str] | None:
    """Everything in a room or on a floor, by Home Assistant's own areas; None when it has none of that name."""
    from app.cortex import house_history

    wanted = _bare(name)
    if not wanted:
        return None
    rooms = house_history.rooms(siris)
    found = [ids for r, ids in rooms.items() if _bare(r) == wanted]
    if not found:
        same = next((names for names in (_UP, _DOWN) if wanted in names), {wanted})
        areas = {a for f, areas in _floors(siris).items() if " ".join(f.lower().split()) in same or _bare(f) == wanted for a in areas} if rooms else set()
        found = [ids for r, ids in rooms.items() if r in areas]
    return {e for ids in found for e in ids} if found else None


def lights(siris: "SirisAI", name: str) -> list[dict[str, Any]]:
    """The lights in a room or on a floor: the ones set there, and the ones named after it that aren't set anywhere."""
    from app.cortex import clarify, house_history

    ids = inside(siris, name)
    here = [s for s in clarify.states(siris) if s["entity_id"].startswith("light.") and s.get("state") not in ("unavailable", "unknown")]
    if ids is None:   # no such area: by name, as long as there's a room of lights
        found = clarify.matching(here, name, ("light",))
        return found if len(found) > 1 else []
    placed = {e for r in house_history.rooms(siris).values() for e in r}
    named = {s["entity_id"] for s in clarify.matching(here, name, ("light",)) if s["entity_id"] not in placed}
    return clarify.one_each([s for s in here if s["entity_id"] in ids or s["entity_id"] in named])


def called(states: list[dict[str, Any]], name: str) -> bool:
    """Something in the house has just that name: "Kitchen Lights" itself, not the Kitchen Light."""
    from app.cortex import clarify

    return any(_bare(clarify.label(s)) == _bare(name) for s in states if s["entity_id"].split(".", 1)[0] in clarify.SWITCHED)


def by_room(siris: "SirisAI", on_only: bool = False) -> dict[str, list[dict[str, Any]]]:
    """{room: its lights}, for the rooms that have any."""
    from app.cortex import clarify, house_history

    states = {s["entity_id"]: s for s in clarify.states(siris) if s["entity_id"].startswith("light.") and s.get("state") not in ("unavailable", "unknown")}
    out = {}
    for name, ids in house_history.rooms(siris).items():
        found = clarify.one_each([states[e] for e in ids if e in states and (not on_only or states[e]["state"] == "on")])
        if found:
            out[name] = found
    return out


# ---- commands ----

def _switch(targets: list[dict[str, Any]], state: str, said: str, data: dict[str, Any] | None = None) -> "QuickPlan":
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan

    ids = [t["entity_id"] for t in targets]
    who = f"the {clarify.label(targets[0])}" if len(ids) == 1 else said
    are = clarify.is_are(clarify.label(targets[0])) if len(ids) == 1 else "are"
    how = f"at {data['brightness_pct']}%" if data and "brightness_pct" in data else state
    return QuickPlan("home_assistant_call_service", {"domain": "light", "service": f"turn_{state}", "entity_id": ids[0] if len(ids) == 1 else ids,
                                                     **({"service_data": data} if data else {})}, f"Done, {who} {are} {how}.")


def _said(name: str) -> str:
    name = " ".join(name.split())
    return f"the lights {name}" if name.lower() in ("upstairs", "downstairs") else f"the {name} lights"


def room_lights(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Turn on the kitchen lights" (or "to 40%"), by what's in the kitchen and not only what's called kitchen."""
    from app.cortex import clarify, quick

    command = quick.parse(re.sub(rf"^(turn|switch|put|set|dim) (on |off )?(?:the )?{_LAMPS} (upstairs|downstairs)", r"\1 \2the \3 lights", text, flags=re.I))
    m = re.fullmatch(rf"(?P<room>.+?) (?P<kind>{_LAMPS})", command.name) if command else None
    if command is None or m is None or siris.tools.get("home_assistant_call_service") is None:
        return None
    states = clarify.states(siris)
    if called(states, command.name) or inside(siris, m.group("room")) is None:
        return None   # there's a light called that, or no such room
    found = lights(siris, m.group("room"))
    named = clarify.matching(states, command.name, ("light",))
    if not 1 <= len(found) <= MOST_LIGHTS or {s["entity_id"] for s in found} <= {s["entity_id"] for s in named}:
        return None   # their names say it already
    if m.group("kind") in ("light", "lamps") and named:   # "the lounge lamps", "the kitchen light": the ones called that
        return None
    if text.lower().startswith("dim ") and (lit := [s for s in found if s["state"] == "on"]):
        found = lit
    return _switch(found, command.service.removeprefix("turn_"), _said(m.group("room")), command.data)


def _which(siris: "SirisAI", state: str, data: dict[str, Any] | None = None) -> "Question | QuickPlan | None":
    """No room to go by: the only one there could be, or a question."""
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan

    rooms = by_room(siris, on_only=state == "off" or bool(data))
    loose = clarify.one_each([s for s in clarify.states(siris) if s["entity_id"].startswith("light.") and s.get("state") not in ("unavailable", "unknown")])
    if state == "off" and loose and not clarify.lit(clarify.states(siris)):
        return QuickPlan("home_assistant_get_state", {"entity_id": loose[0]["entity_id"]}, "The lights are already off.") if siris.tools.get("home_assistant_get_state") else None
    placed = {s["entity_id"] for found in rooms.values() for s in found}
    others = [s for s in loose if s["entity_id"] not in placed and (state == "on" and not data or s["state"] == "on")]
    options = [(f"{name} lights", _switch(found, state, f"the {name} lights", data)) for name, found in rooms.items()]
    options += [(clarify.label(s), _switch([s], state, "", data)) for s in others]
    if len(options) == 1:
        return options[0][1]
    if not 2 <= len(options) <= MOST_ROOMS:
        return None
    names = [label.removesuffix(" lights") if label.endswith(" lights") else label for label, _ in options]
    asks = f"Which lights: the {', the '.join(names)}, or all of them?" if state == "off" else f"Which lights: the {', the '.join(names[:-1])} or the {names[-1]}?"
    return Question([Option(label, p.tool, p.arguments, p.reply) for label, p in options], text=asks)


def _brightness(siris: "SirisAI", up: bool, where: str | None) -> "Question | QuickPlan | None":
    """Too dark: brighter, or on when they're off. Too bright: dimmer."""
    from app.cortex.quick import QuickPlan

    if where is None:
        if not up:
            return None   # app/cortex/comforts.py asks about the ones that are lit
        if not by_room(siris, on_only=True):
            return _which(siris, "on")
        # 4.111.0: some are on, so it could be any room: the lit ones brighter, the dark ones on
        rooms = [(r, p) for r in by_room(siris) if isinstance(p := _brightness(siris, up, r), QuickPlan)]
        if len(rooms) == 1:
            return rooms[0][1]
        if not 2 <= len(rooms) <= MOST_ROOMS:
            return None
        names = [r for r, _ in rooms]
        return Question([Option(f"{r} lights", p.tool, p.arguments, p.reply) for r, p in rooms], text=f"In which room: the {', the '.join(names[:-1])} or the {names[-1]}?")
    found = lights(siris, where)
    lit = [s for s in found if s["state"] == "on"]
    if not found or (not lit and not up):
        return None
    if not lit:
        return _switch(found, "on", _said(where))
    levels = [float((s.get("attributes") or {}).get("brightness") or 255) / 255 * 100 for s in lit]
    now = sum(levels) / len(levels)
    if up and now >= 95 and len(lit) < len(found):   # as bright as they go: the others as well
        return _switch(found, "on", _said(where))
    return _switch(lit, "on", _said(where), {"brightness_pct": max(5, min(100, round(now + (25 if up else -25))))})


def bare(siris: "SirisAI", text: str) -> "Question | QuickPlan | None":
    """The lights, without saying which: the room you're in, or a question."""
    if siris.tools.get("home_assistant_call_service") is None:
        return None
    where = _room.get()
    plain = _IN_HERE.sub("", text).strip()
    if m := _BARE.match(plain):
        state = next(g for g in m.groups() if g).lower()
        found = lights(siris, where) if where is not None else []
        return _switch(found, state, _said(str(where))) if found else _which(siris, state)
    if m := _IN_ROOMS.match(plain):
        rooms = [lights(siris, r) if inside(siris, r) is not None else [] for r in (m.group("a"), *re.split(r",? and (?:the )?|, (?:the )?", m.group("rest")))]
        if not all(rooms):
            return None
        both = list({s["entity_id"]: s for found in rooms for s in found}.values())
        return _switch(both, m.group("s").lower(), f"the lights in the {m.group('a')}{m.group('rest_all')}")
    if (m := _BRIGHT.match(plain)) and where is not None:
        return _brightness(siris, m.group("way").lower() == "brighter", where)
    if m := _DARK.match(plain):
        how = (m.group("how") or m.group("how2") or "dark").lower()
        named = m.group("room") or m.group("room2") or m.group("room3")
        if named and (named.lower() in ("it", "tv", "screen", "outside", "there") or not lights(siris, named)):
            return None
        return _brightness(siris, how != "bright", named or where)
    return None


# ---- all but one ----

def _keep(siris: "SirisAI", said: str, states: list[dict[str, Any]]) -> set[str] | None:
    """What to leave as it is; None when one of them isn't known."""
    from app.cortex import clarify
    from app.cortex.quick import DOMAINS

    kept: set[str] = set()
    for piece in re.split(r",? (?:and|or) |, ", said):
        name = re.sub(r"^(?:for |in )?(?:the |my |our )?", "", piece.strip(), flags=re.I)
        found = {s["entity_id"] for s in clarify.matching(states, name, (*DOMAINS, "media_player", "climate"))} if name else set()
        found |= inside(siris, re.sub(rf" {_LAMPS}$", "", name, flags=re.I)) or set()
        if not found and _HEATER.match(name) and len(units := [s["entity_id"] for s in states if s["entity_id"].startswith("climate.")]) == 1:
            found = set(units)   # 4.105.2: the heater is the air conditioner where that's what heats
        if not found:
            return None
        kept |= found
    return kept


def _without(states: list[dict[str, Any]], kept: set[str]) -> list[dict[str, Any]]:
    """Without what's kept, and without a group that has one of them in it."""
    from app.cortex import clarify

    return [s for s in states if s["entity_id"] not in kept and not clarify._members(s) & kept]  # noqa: SLF001


def all_but(siris: "SirisAI", text: str) -> "Several | QuickPlan | None":
    """"Turn off all the lights except the lounge lamp"."""
    from app.cortex import clarify, later
    from app.cortex.quick import QuickPlan

    found = _parted(siris, text)
    if found is None or found[0] != "lights" or siris.tools.get("home_assistant_call_service") is None:
        return None
    _, kept, area = found
    lit = clarify.lit(_without([s for s in clarify.states(siris) if area is None or s["entity_id"] in area], kept))
    if not lit:
        tool = siris.tools.get("home_assistant_get_state")
        return QuickPlan("home_assistant_get_state", {"entity_id": sorted(kept)[0]}, "No other lights are on.") if tool else None
    names = [clarify.label(s) for s in lit]
    said = f"Done, the {', the '.join(names[:-1])} and the {names[-1]} are off." if 1 < len(names) <= 4 else f"Done, the other {len(names)} lights are off." if len(names) > 1 \
        else f"Done, the {names[0]} {clarify.is_are(names[0])} off."
    steps = []
    for domain in ("light", "switch"):
        ids = [s["entity_id"] for s in lit if s["entity_id"].startswith(f"{domain}.")]
        if ids:
            steps.append(QuickPlan("home_assistant_call_service", {"domain": domain, "service": "turn_off", "entity_id": ids[0] if len(ids) == 1 else ids}, said))
    return steps[0] if len(steps) == 1 else later.Several(steps, said)


def everything_but(siris: "SirisAI", text: str) -> set[str] | None:
    """What "turn everything off except the heater" leaves on; None when that isn't what was said."""
    found = _parted(siris, text)
    return found[1] if found is not None and found[0] == "everything" and found[2] is None else None


def left_alone(siris: "SirisAI", text: str) -> str | None:
    """4.105.2: "turn everything off except the heater", with nothing it knows by that name. What wasn't recognised, so that is
    said; the model, given it instead, turned off every light."""
    from app.cortex import clarify, spoken

    m = _EXCEPT.match(text)
    if m is None or not re.search(r"\b(?:off|out)\b", m.group("what"), re.I):
        return None
    if not any(_ALL_OFF.match(re.sub(r"^(turn|switch|shut) (.+) off$", r"\1 off \2", said, flags=re.I)) for said in (m.group("what"), spoken.command(m.group("what")))):
        return None
    return m.group("keep") if _keep(siris, m.group("keep"), clarify.states(siris)) is None else None


def _parted(siris: "SirisAI", text: str) -> tuple[str, set[str], set[str] | None] | None:
    from app.cortex import clarify, spoken

    m = _EXCEPT.match(text)
    what = next((w for said in ((m.group("what"), spoken.command(m.group("what"))) if m else ())
                 if (w := _ALL_OFF.match(re.sub(r"^(turn|switch|shut) (.+) off$", r"\1 off \2", said, flags=re.I)))), None)
    if m is None or what is None or not re.search(r"\b(?:off|out)\b", m.group("what"), re.I):
        return None
    place = (what.group("room") or what.group("room2") or "").strip()
    area = None
    if place:
        area = inside(siris, place)
        if area is None:
            return None
    kept = _keep(siris, m.group("keep"), clarify.states(siris))
    return None if kept is None else ("everything" if what.group("kind").lower() == "everything" else "lights", kept, area)


__all__ = ["left_alone", "all_but", "bare", "by_room", "called", "depends", "everything_but", "fill", "inside", "lights", "room", "room_lights", "set_room"]
