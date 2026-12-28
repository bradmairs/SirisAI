"""Brighter, warmer, louder, open and shut, without the model (4.87.0).

"Dim the lounge lights", "turn the heater up a bit", "volume down", "make the lamp blue", "close the blinds", "lock the
front door". A small model has to read the level it's at, do the sum and fill in the right setting; here it's read from
Home Assistant and worked out. Each of these is planned only when it's plain which one thing (or room of lights) is
meant. What needs an OK still asks for it: planning a lock here only means the right door is named in the question.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex.clarify import Question

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_BIT = r"(?P<bit> a (?:little )?(?:bit|little|touch|notch)| slightly| a lot| much)?"
_NAME = r"(?:the |my )?(?P<name>[\w'&\- ]+?)"
_BY = r"(?: by)?(?: (?P<n>\d{1,3}(?:\.5)?) ?(?P<unit>%|percent|degrees?|°c?|c)?)?"
_UP_DOWN = re.compile(rf"^(?:turn|bring|put) (?:{_NAME} (?P<way>up|down)|(?P<way2>up|down) {_NAME.replace('<name>', '<name2>')}){_BIT}{_BY}{_BIT.replace('<bit>', '<bit2>')}$", re.I)
_BRIGHTER = re.compile(rf"^(?:make {_NAME}{_BIT} (?P<way>brighter|dimmer|darker)|(?P<way2>brighten|dim)(?: up| down)? {_NAME.replace('<name>', '<name2>')}{_BIT.replace('<bit>', '<bit2>')})$", re.I)
_WARMER = re.compile(rf"^make (?:it|{_NAME}|it in {_NAME.replace('<name>', '<name2>')}){_BIT} (?P<way>warmer|hotter|cooler|colder)(?: in (?:here|{_NAME.replace('<name>', '<name3>')}))?$", re.I)
_VOLUME = re.compile(rf"^(?:(?:turn |put )?(?:the )?volume (?P<way>up|down)|(?:turn|put) (?P<way2>up|down) the volume|(?:make it |a bit |turn it )?(?P<way3>louder|quieter)){_BIT}"
                     rf"(?: (?:on|in) {_NAME})?$|^(?:turn|put) (?P<way4>up|down) {_NAME.replace('<name>', '<name2>')} volume$|^(?:turn|put) {_NAME.replace('<name>', '<name3>')} volume (?P<way5>up|down)$", re.I)
_VOLUME_TO = re.compile(rf"^(?:set |turn |put )?(?:the )?volume (?:(?:on|of|in|for) {_NAME} )?(?:to |at |down to |up to )?(?P<pct>\d{{1,3}}) ?(?:%|percent)?(?: (?:on|in) (?P<name2>(?:the |my )?[\w'&\- ]+?))?$", re.I)
_PLAYER = re.compile(r"^(?P<action>pause|play|resume|stop|mute|unmute|next|skip|previous)(?: (?:it|this|that|the music|music|(?:this |the |the next )?episode|the song|this song|that song|song|track|this track|the next song))?$", re.I)
_SKIP = re.compile(r"^(?:next|skip|previous)\b|\b(?:song|track)$", re.I)
_COLOUR = re.compile(rf"^(?:turn|make|set|change|switch) {_NAME}(?: to)? (?P<colour>red|green|blue|yellow|orange|purple|pink|cyan|turquoise|magenta|gold|teal|lavender|"
                     r"warm white|soft white|cool white|bright white|daylight|white)$", re.I)
_HEAT_TO = re.compile(r"^(?:set|turn|put) (?:the |my )?(?P<name>(?:[\w']+ ){0,3}(?:heat|heating|heater|thermostat|aircon|air ?con|ac|a/c|temperature))(?: up| down| on)? (?:to|at) "
                      r"(?P<deg>\d{2}(?:\.5)?)(?: ?(?:degrees|°c?|c))?$", re.I)
_LEVEL = re.compile(rf"^(?:set|turn|put|dim|bring) {_NAME}(?: up| down)? (?:to|at) (?P<pct>\d{{1,3}})$", re.I)
_OPEN = re.compile(r"^(?P<what>open|close|shut|lock|unlock) (?:up )?(?:the |my )?(?P<name>[\w'\- ]+?)$", re.I)

_KELVIN = {"warm white": 2700, "soft white": 3000, "white": 4000, "cool white": 4500, "bright white": 5000, "daylight": 6000}
_COLOUR_MODES = {"hs", "xy", "rgb", "rgbw", "rgbww"}
_HEATERS = frozenset("heat heating heater thermostat aircon air con ac a/c temperature".split())
_GUARDED_COVERS = {"garage", "door", "gate"}
_BIG, _SMALL = 25, 10


def _here(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return [s for s in clarify.states(siris) if s.get("state") not in ("unavailable", "unknown")]


def _first(m: re.Match[str], *names: str) -> str:
    groups = m.groupdict()
    return next((groups[n].strip().lower() for n in names if groups.get(n)), "")


def _attr(state: dict[str, Any], name: str) -> float | None:
    value = (state.get("attributes") or {}).get(name)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _call(domain: str, service: str, targets: list[dict[str, Any]], data: dict[str, Any], reply: str) -> "QuickPlan":
    from app.cortex.quick import QuickPlan

    ids = [t["entity_id"] for t in targets]
    return QuickPlan("home_assistant_call_service", {"domain": domain, "service": service, "entity_id": ids[0] if len(ids) == 1 else ids,
                                                     **({"service_data": data} if data else {})}, reply)


def _names(targets: list[dict[str, Any]]) -> tuple[str, str]:
    from app.cortex import clarify

    names = [f"the {clarify.label(t)}" for t in targets]
    if len(names) > 4:
        return f"all {len(names)} lights", "are"
    return (names[0], clarify.is_are(names[0])) if len(names) == 1 else (f"{', '.join(names[:-1])} and {names[-1]}", "are")


def _lights(siris: "SirisAI", name: str) -> list[dict[str, Any]]:
    """The one light a name fits, or a room's lights; [] when it isn't plain."""
    from app.cortex import clarify, quick

    if all(w in clarify._GENERIC for w in name.split()):  # noqa: SLF001 - "the lights": which room is the model's to work out
        here = _here(siris)
        if " " in name and (called := clarify.matching(here, name, ("light",), exact=True)):   # "TV Lights"
            return called
        lit = clarify.one_each([s for s in here if s["entity_id"].startswith("light.") and s["state"] == "on"])
        return lit if len(lit) == 1 else []
    from app.cortex import here as rooms

    room = re.sub(r" (?:lights|lighting)$", "", name)
    if room != name and rooms.inside(siris, room) is not None and not rooms.called(_here(siris), name) and 1 < len(all_there := rooms.lights(siris, room)) <= rooms.MOST_LIGHTS:
        return all_there   # 4.96.0: the kitchen's lights, whatever they're called
    found = clarify.matching(_here(siris), name, ("light",))
    if len(found) == 1 or (clarify.plural_lights(name, found) and len(found) <= quick.MOST_TOGETHER):
        return found
    in_there = rooms.lights(siris, re.sub(r" (?:lights?|lighting)$", "", name))   # 4.96.0: "make the lounge brighter"
    return in_there if len(in_there) <= rooms.MOST_LIGHTS else []


def _brightness(siris: "SirisAI", name: str, up: bool, bit: str, amount: float | None, dim: bool = False) -> "QuickPlan | None":
    targets = _lights(siris, name)
    if not targets:
        return None
    lit = [t for t in targets if t["state"] == "on"]
    if not lit and not up:
        return None   # they're off already: the model can say so
    step = amount or (_SMALL if "bit" in bit or "little" in bit or "touch" in bit or "notch" in bit or "slightly" in bit else 40 if bit else _BIG)
    levels = [(b or 255) / 255 * 100 for b in (_attr(t, "brightness") for t in lit)]
    now = sum(levels) / len(levels) if levels else 30
    if dim and not bit and amount is None:
        to = 30.0 if now > 40 else now / 2
    else:
        to = now + step if up else now - step
    pct = max(5, min(100, round(to)))
    who, are = _names(lit or targets)
    return _call("light", "turn_on", lit or targets, {"brightness_pct": pct}, f"Done, {who} {are} at {pct}%.")


def _whiter(siris: "SirisAI", name: str, warmer: bool, bit: str) -> "QuickPlan | None":
    """"Make the lounge lamps a bit warmer": the colour of the light, not the heating. The model turned the brightness
    up and said it was warmer."""
    targets = [t for t in _lights(siris, name) if t["state"] == "on"]
    if not targets or not all("color_temp" in ((t.get("attributes") or {}).get("supported_color_modes") or []) for t in targets):
        return None
    now = [k for k in (_attr(t, "color_temp_kelvin") for t in targets) if k]
    step = 400 if "bit" in bit or "little" in bit or "touch" in bit or "slightly" in bit else 1500 if bit else 800
    to = sum(now) / len(now) + (-step if warmer else step) if now else 2700 if warmer else 5000   # it was blue, say
    low, high = max(_attr(t, "min_color_temp_kelvin") or 2000 for t in targets), min(_attr(t, "max_color_temp_kelvin") or 6500 for t in targets)
    who, are = _names(targets)
    return _call("light", "turn_on", targets, {"color_temp_kelvin": round(max(low, min(high, to)))}, f"Done, {who} {are} a {'warmer' if warmer else 'cooler'} white.")


def _temperature(siris: "SirisAI", name: str, *, to: float | None = None, by: float | None = None) -> "QuickPlan | None":
    from app.cortex import clarify

    words = [w for w in name.split() if w not in _HEATERS]
    heaters = [s for s in _here(siris) if s["entity_id"].startswith("climate.")]
    if words:
        heaters = clarify.matching(heaters, " ".join(words), ("climate",))
    if len(heaters) != 1:
        return None
    heater = heaters[0]
    if by is not None:
        now = _attr(heater, "temperature")
        if now is None or heater["state"] == "off":
            return None
        to = now + by
    if to is None or not 10 <= to <= 32:
        return None
    return _call("climate", "set_temperature", [heater], {"temperature": to}, f"Done, the {clarify.label(heater)} is set to {to:g}°.")


_TV_NAME = re.compile(r"^(?:the )?(?P<room>[\w' ]+ )?(?:tv|telly|television)$", re.I)


def _player(siris: "SirisAI", name: str, states: tuple[str, ...] = ("playing",)) -> dict[str, Any] | None:
    """The named speaker or TV; with no name, the only one playing, or the only one there is."""
    from app.cortex import clarify
    from app.cortex import here as rooms

    players = [s for s in _here(siris) if s["entity_id"].startswith("media_player.")]
    if name:
        everything = players
        players = clarify.matching(players, name, ("media_player",))
        if not players and (tv := _TV_NAME.match(name)):   # 4.118.0: "the tv", when none is called that
            from app.cortex import devices

            sets = devices._tvs(everything)  # noqa: SLF001
            where = (tv.group("room") or "").strip()
            players = [s for s in clarify.matching(sets, where, ("media_player",))] if where else sets
        return players[0] if len(players) == 1 else None
    active = [p for p in players if p["state"] in states]
    if len(active) > 1 and rooms.room():   # 4.98.0: "turn the music down", said in the kitchen
        from app.cortex import around

        near = around._speaker_in(siris, rooms.room() or "")  # noqa: SLF001
        return near if near in active else None
    return active[0] if len(active) == 1 else players[0] if len(players) == 1 and not active else None


def _control(siris: "SirisAI", player: dict[str, Any] | None, action: str, said: str, **more: Any) -> "QuickPlan | None":
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan

    if player is None or siris.tools.get("home_assistant_media_control") is None:
        return None
    return QuickPlan("home_assistant_media_control", {"player": player["entity_id"], "action": action, **more}, said.format(clarify.label(player)))


def _volume(siris: "SirisAI", name: str, up: bool, bit: str, amount: float | None = None) -> "QuickPlan | None":
    player = _player(siris, name)
    level = _attr(player, "volume_level") if player else None
    if player is None or level is None:
        return None
    step = amount or (5 if "bit" in bit or "little" in bit or "slightly" in bit else 20 if bit else 10)
    pct = max(0, min(100, round(level * 100 + (step if up else -step))))
    return _control(siris, player, "volume", f"Done, the {{}} is at {pct}% volume.", volume_percent=pct)


def _up_down(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import clarify

    name, up = _first(m, "name", "name2"), _first(m, "way", "way2") == "up"
    bit, amount = _first(m, "bit", "bit2"), float(m.group("n")) if m.group("n") else None
    if set(name.split()) & {"volume", "sound", "music"}:
        return _volume(siris, " ".join(w for w in name.split() if w not in ("volume", "sound", "music", "the")), up, bit, amount)
    if name.split()[-1] in _HEATERS:
        return _temperature(siris, name, by=(1 if up else -1) * (amount or (2 if "lot" in bit or "much" in bit else 1)))
    if amount is not None and _first(m, "unit").startswith(("d", "c", "\u00b0")):
        return _temperature(siris, name, by=(1 if up else -1) * amount)
    if any(w in ("light", "lights", "lamp", "lamps") for w in name.split()):
        return _brightness(siris, name, up, bit, amount)
    found = clarify.matching(_here(siris), name, ("light", "media_player", "climate"))
    if len(found) != 1 and not all(w in clarify._GENERIC for w in name.split()):  # noqa: SLF001
        return None
    kind = found[0]["entity_id"].split(".", 1)[0] if len(found) == 1 else "media_player"
    return {"light": lambda: _brightness(siris, name, up, bit, amount), "media_player": lambda: _volume(siris, name, up, bit, amount),
            "climate": lambda: _temperature(siris, name, by=(1 if up else -1) * (amount or 1))}[kind]()


def _colour(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import devices

    targets, colour = devices._the_lights(siris, _first(m, "name")), m.group("colour").lower()  # noqa: SLF001
    if _first(m, "name") in ("lights", "all lights", "all the lights"):   # 4.106.0: the ones that are on, and can
        can = [t for t in targets if set((t.get("attributes") or {}).get("supported_color_modes") or []) & _COLOUR_MODES]
        targets = can or targets
    modes = [set((t.get("attributes") or {}).get("supported_color_modes") or []) for t in targets]
    kelvin = _KELVIN.get(colour)
    if not targets or not all(have & _COLOUR_MODES or (kelvin and "color_temp" in have) for have in modes):
        return None
    who, are = _names(targets)
    return _call("light", "turn_on", targets, {"color_temp_kelvin": kelvin} if kelvin else {"color_name": colour}, f"Done, {who} {are} {colour}.")


# 4.109.0
_BLINDS = r"(?:blinds?|curtains?|shades?|shutters?|awnings?)"
_PART = re.compile(rf"^(?:open|close|shut|set|put|move|lower|raise) (?:all )?(?:the |my )?(?P<name>[\w'\- ]*?{_BLINDS}) (?:(?P<half>half ?way|half|part ?way)(?: (?:open|closed|up|down))?|(?:to |at )?(?P<pct>\d{{1,3}}) ?(?:%|percent)?(?P<shut> (?:closed|shut|down))?|(?P<way>up|down|open|closed)?(?: ?by)? ?(?P<bit>a (?:little )?(?:bit|little)(?: more)?))$", re.I)
_MUTE = re.compile(r"^(?P<what>mute|unmute|silence) (?:the |my )?(?P<name>[\w'\- ]+)$", re.I)


def _part_way(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | Question | None":
    """"Open the blinds halfway", for those that can stop there."""
    from app.cortex import clarify

    name = m.group("name").lower()
    found = [s for s in clarify.matching(_here(siris), name, ("cover",)) if (s.get("attributes") or {}).get("device_class") not in _GUARDED_COVERS]
    can = [s for s in found if int((s.get("attributes") or {}).get("supported_features") or 0) & 4]
    if not can or len(can) != len(found) or len(found) > 1 and not name.endswith("s"):
        return None
    if m.group("bit"):
        if len(can) != 1 or not isinstance(now := (can[0].get("attributes") or {}).get("current_position"), (int, float)):
            return None
        shut = m.group(0).lower().startswith(("close", "shut", "lower")) or (m.group("way") or "").lower() in ("down", "closed")
        to: int = max(0, min(100, round(now) + (-20 if shut else 20)))
    else:
        to = 50 if m.group("half") else int(m.group("pct"))
        if to > 100:
            return None
        if m.group("shut"):
            to = 100 - to
    who, are = _names(can)
    return _call("cover", "set_cover_position", can, {"position": to}, f"Done, {who} {are} going to {to}% open.")


def _mute(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    name = m.group("name").lower()
    player = _player(siris, name)
    said = m.group("what").lower().replace("silence", "mute")
    return _control(siris, player, said, f"Done, the {{}} is {said}d.")


def _open_shut(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | Question | None":
    from app.cortex import clarify

    what, name = {"shut": "close"}.get(m.group("what").lower(), m.group("what").lower()), re.sub(r"^(?:all|every one)(?: of)?(?: the| my)? ", "", m.group("name").lower())
    domain = "lock" if what in ("lock", "unlock") else "cover"
    found = clarify.matching(_here(siris), name, (domain,))
    if not found:
        return None
    service = what if domain == "lock" else f"{what}_cover"
    doing = {"open": "opening", "close": "closing", "lock": "locked", "unlock": "unlocked"}[what]
    plain = all((s.get("attributes") or {}).get("device_class") not in _GUARDED_COVERS and "garage" not in clarify.label(s).lower() for s in found)
    if len(found) == 1 or (domain == "cover" and plain and name.endswith("s") and len(found) <= 8):   # "the blinds" are all of them
        who, are = _names(found)
        return _call(domain, service, found, {}, f"Done, {who} {are} {doing}.")
    if len(found) > clarify.MOST:
        return None
    plans = [_call(domain, service, [s], {}, f"Done, the {clarify.label(s)} is {doing}.") for s in found]
    return Question([clarify.Option(clarify.label(s), p.tool, p.arguments, p.reply) for s, p in zip(found, plans, strict=True)])


def plan(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """`text` as app/cortex/spoken.py leaves it."""
    if m := _VOLUME.match(text):
        way = _first(m, "way", "way2", "way3", "way4", "way5")
        return _volume(siris, _first(m, "name", "name2", "name3"), way in ("up", "louder"), _first(m, "bit"))
    if (m := _VOLUME_TO.match(text)) and int(m.group("pct")) <= 100:
        return _control(siris, _player(siris, _first(m, "name", "name2")), "volume", f"Done, the {{}} is at {int(m.group('pct'))}% volume.", volume_percent=int(m.group("pct")))
    if m := _PLAYER.match(text):
        said = m.group("action").lower()
        action = {"resume": "play", "skip": "next"}.get(said, said)
        if action in ("next", "previous", "play", "pause", "mute", "unmute") or " " in text:   # "stop" by itself is for SirisAI
            words = {"play": "playing", "pause": "paused", "stop": "stopped", "mute": "muted", "unmute": "unmuted"}
            reply = f"Done, the {{}} is {words[action]}." if action in words else f"Done, {action} on the {{}}."
            return _control(siris, _player(siris, "", ("paused",) if action == "play" else ("playing",)), action, reply)
        return None
    if m := _HEAT_TO.match(text):
        return _temperature(siris, m.group("name").lower(), to=float(m.group("deg")))
    if m := _WARMER.match(text):
        bit = _first(m, "bit")
        up = 1 if m.group("way").lower() in ("warmer", "hotter") else -1
        if re.search(r"\b(?:lights?|lamps?)$", m.group("name") or "", re.I):
            return _whiter(siris, _first(m, "name"), up > 0, bit)
        return _temperature(siris, _first(m, "name", "name2", "name3"), by=up * (2 if "lot" in bit or "much" in bit else 1))
    if m := _BRIGHTER.match(text):
        way = _first(m, "way", "way2")
        return _brightness(siris, _first(m, "name", "name2"), way in ("brighter", "brighten"), _first(m, "bit", "bit2"), None, dim=way == "dim")
    if m := _COLOUR.match(text):
        return _colour(siris, m)
    if m := _UP_DOWN.match(text):
        return _up_down(siris, m)
    if (m := _LEVEL.match(text)) and int(m.group("pct")) <= 100 and re.search(r"\b(?:lights?|lamps?)$", m.group("name"), re.I):
        targets, pct = _lights(siris, m.group("name").lower()), int(m.group("pct"))
        who, are = _names(targets) if targets else ("", "")
        return _call("light", "turn_on" if pct else "turn_off", targets, {"brightness_pct": pct} if pct else {}, f"Done, {who} {are} {f'at {pct}%' if pct else 'off'}.") if targets else None
    if (m := _PART.match(text)) and (found := _part_way(siris, m)) is not None:
        return found
    if m := _OPEN.match(text):
        return _open_shut(siris, m)
    if m := _MUTE.match(text):
        return _mute(siris, m)
    return None


__all__ = ["plan"]
