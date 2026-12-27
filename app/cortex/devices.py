"""The rest of the house, without the model (4.105.0).

The vacuum ("start the vacuum", "is it done?"), fans ("fan on low"), the alarm ("arm the alarm"), a TV's input, heating by
room, which windows are open; and more to do with lights: "make the lounge cosy", "flash the lamp", "fade the bedroom off
over 10 minutes", "what colour is the lamp?", "put the lights back". What a light can't do is said, instead of the model
trying it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _join, _Miss, _rows, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

HA = "home_assistant_call_service"
_VAC = r"(?:the |my |our )?(?:robot |robo ?)?(?:vacuum|vac|hoover|roomba|robovac|vacuum cleaner|robot)"
_VACUUM = re.compile(rf"^(?:(?P<start>start|run|begin) {_VAC}(?: up)?(?: cleaning)?|(?P<start2>vacuum|hoover)(?: the (?:house|floors?|place))?|(?P<home>send|return|take) {_VAC} (?:back )?(?:home|to (?:its|the) (?:dock|base|charger))|(?P<home2>dock) {_VAC}"
                     rf"|(?P<stop>stop) {_VAC}(?: cleaning)?|(?P<pause>pause) {_VAC}|(?P<find>find) {_VAC})$", re.I)
_VACUUM_IS = _rx(rf"(?:is|has) {_VAC} (?:still )?(?:done|finished|running|cleaning|going|on|stuck|docked|charging|home|charged)(?: yet)?|where(?:'s| is) {_VAC}|what(?:'s| is) {_VAC} (?:doing|up to)|how(?:'s| is) {_VAC}(?: going| doing)?")
_FAN = re.compile(r"^(?:(?:set|turn|put) (?:the |my )?(?P<name>(?:[\w']+ )*?)fan(?: speed)?(?: on)?(?: (?:to|at|on))? (?P<to>\d{1,3} ?(?:%|percent)?|low|medium|high|full|max)(?: speed)?|(?:the )?(?P<name2>(?:[\w']+ )*?)fan (?:on|to) (?P<to2>low|medium|high|full|max)"
                  r"|turn (?:the |my )?(?P<name3>(?:[\w']+ )*?)fan (?P<way>up|down)(?: a (?:little )?(?:bit|little|notch))?|turn (?P<way2>up|down) (?:the |my )?(?P<name4>(?:[\w']+ )*?)fan(?: a (?:little )?(?:bit|little|notch))?)$", re.I)
_SPEED = {"low": 33, "medium": 66, "high": 100, "full": 100, "max": 100}
_ARM = re.compile(r"^(?:arm (?:the )?(?:house |home |security |burglar )?(?:alarm|alarm system|security system|house)|(?:set|turn on|activate) (?:the )?(?:(?:house|home|security|burglar) alarm|(?:alarm|security) system))(?: (?:to|for|in|on))?(?: (?:the )?(?P<how>home|away|night|stay))?(?: mode)?$", re.I)
_ARMED = _rx(r"(?:is|did i (?:set|arm)) (?:the )?(?:house |home |security |burglar )?(?:alarm|alarm system|security system)(?: (?:on|off|set|armed|disarmed|activated))?")
_ARMED_AS = {"disarmed": "The alarm is off.", "armed_away": "The alarm is on, set to away.", "armed_home": "The alarm is on, set to home.", "armed_night": "The alarm is on, set to night.",
             "armed_vacation": "The alarm is on, set to holiday.", "arming": "The alarm is about to come on.", "pending": "The alarm is waiting for its code.", "triggered": "The alarm has been set off!"}
_SOURCE = re.compile(r"^(?:(?:switch|change|set|put) (?:the |my )?(?P<name>[\w' ]+?)(?:'s)?(?: input| source| channel)? (?:to|onto|on to) (?P<to>[\w'+ ]+)|(?:put|open) (?P<to2>[\w'+ ]+) (?:on|up on) (?:the |my )?(?P<name2>[\w' ]+))$", re.I)
_TV = re.compile(r"^(?P<action>pause|play|resume|stop|mute|unmute) (?:the |my )?(?:tv|telly|television)$", re.I)
_HEAT = re.compile(r"^(?:heat|warm|cool) (?:up |down )?(?:the |my )?(?P<name>[\w' ]+?) (?:up |down )?to (?P<deg>\d{2}(?:\.5)?)(?: ?(?:degrees|\u00b0c?|c))?$", re.I)
_HEATING = re.compile(r"^(?:turn|switch|put) (?:(?P<s>on|off) (?:the |my )?(?:heat|heating|heater)|(?:the |my )?(?:heat|heating|heater) (?P<s2>on|off))$", re.I)
_OPEN = _rx(r"what(?:'s| is) (?:still )?open|(?:are|is) (?:there )?(?:any|all)(?: of)?(?: the)? (?P<kind>windows?|doors?)(?: still| left)? (?P<state>open|closed|shut)|(?:which|what) (?P<kind2>windows?|doors?) (?:are|is)(?: still)? open|(?:did i leave|have i left) (?:any |the )?(?P<kind3>windows?|doors?) open")
_WARM = _rx(r"is it (?:too |very |really |still )?(?:warm|hot|cold|cool|freezing|chilly|stuffy) in (?:the |my )?(?P<room>(?!here\b)[\w' ]+?)")

_LIGHTS = r"(?:the |my )?(?P<name>[\w' ]+?)"
_MOOD = re.compile(rf"^(?:make|get|set) {_LIGHTS}(?: to| look| feel)?(?: (?:nice and|a bit|more))? (?P<mood>cosy|cozy|relaxing|relaxed|romantic|moody|bright|bright white)$", re.I)
_MOODS = {"cosy": (35, 2400), "cozy": (35, 2400), "relaxing": (40, 2500), "relaxed": (40, 2500), "romantic": (20, 2200), "moody": (20, 2200), "bright": (100, 4500), "bright white": (100, 5000)}
_WHITER = re.compile(rf"^(?:make|turn|set) {_LIGHTS}(?: to)?(?P<bit> a (?:little )?(?:bit|little|touch))? (?:a )?(?P<way>warmer|cooler|colder) white$", re.I)
_FLASH = re.compile(rf"^(?:flash|blink) {_LIGHTS}(?: on and off)?$", re.I)
_LEN = r"(?P<n>\d{1,3}|an?|half an) (?P<unit>seconds?|minutes?|hours?)"
_FADE = re.compile(rf"^(?:(?P<slow>slowly |gradually )?(?P<verb>fade|dim|brighten|turn|bring)(?: (?P<way>on|off|out|in|up|down))? {_LIGHTS}(?: (?P<way2>on|off|out|in|up|down))?(?: to (?P<pct>\d{{1,3}}) ?(?:%|percent)?)?(?P<slow2> slowly| gradually)?(?: over {_LEN})?)$", re.I)
_COLOUR_IS = _rx(rf"what colou?r (?:is|are) {_LIGHTS}(?: (?:set to|on|right now|now))?")
_BRIGHT_IS = _rx(rf"how bright (?:is|are) {_LIGHTS}(?: (?:right now|now))?|what(?:'s| is) (?:the )?brightness (?:of|on) {_LIGHTS.replace('<name>', '<name2>')}|what (?:brightness|percent(?:age)?) (?:is|are) {_LIGHTS.replace('<name>', '<name3>')}(?: (?:at|on))?")
_BACK = re.compile(r"^put (?:the |my |all the )?(?:[\w' ]+ )?lights? back(?: (?:to )?(?:how|the way|what|like) (?:they|it) (?:were|was)(?: before)?| like before| to normal)?$", re.I)
_UNDO_THE = re.compile(r"^undo (?:the |my )(?P<what>[\w' ]+)$", re.I)
_YOU_DID = _rx(r"what did you (?:just )?(?:do|change) (?:to|with) (?:the |my )?(?P<what>[\w' ]+?)(?: (?:just now|before))?")   # "what did you just do?" may be something that can't be undone
CANT_FADE = "can't fade by itself"
LONGEST = 3600


def _states(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return [s for s in clarify.states(siris) if s.get("state") not in ("unavailable", "unknown")]


def _one(siris: "SirisAI", domain: str, name: str = "") -> dict[str, Any] | None:
    """The one of that kind, by name when there's more than one."""
    from app.cortex import clarify

    every = [s for s in _states(siris) if s["entity_id"].startswith(f"{domain}.")]
    if name.strip():
        every = clarify.matching(every, name.strip(), (domain,))
    return every[0] if len(every) == 1 else None


def _do(entity: "str | list[str]", service: str, reply: str, **data: Any) -> "QuickPlan":
    from app.cortex.quick import QuickPlan

    domain = (entity if isinstance(entity, str) else entity[0]).split(".", 1)[0]
    return QuickPlan(HA, {"domain": domain, "service": service, "entity_id": entity, **({"service_data": data} if data else {})}, reply)


def _attr(s: dict[str, Any], name: str) -> Any:
    return (s.get("attributes") or {}).get(name)


def _group(m: re.Match[str], stem: str) -> str:
    return next((v.strip() for k, v in m.groupdict().items() if k.rstrip("0123456789") == stem and v), "")


# ---- the vacuum, fans, the alarm, a TV, heating ----

def _vacuum(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    robot = _one(siris, "vacuum")
    if robot is None:
        return None
    what = next(k.rstrip("2") for k, v in m.groupdict().items() if v)
    service, reply = {"start": ("start", "Okay, the vacuum has started."), "home": ("return_to_base", "Okay, the vacuum's heading home."), "stop": ("stop", "Okay, the vacuum has stopped."),
                      "pause": ("pause", "Okay, the vacuum is paused."), "find": ("locate", "Listen for it: the vacuum's making a noise.")}[what]
    return _do(robot["entity_id"], service, reply)


def _fan(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import clarify

    fan = _one(siris, "fan", _group(m, "name"))
    if fan is None:
        return None
    way, to = _group(m, "way").lower(), _group(m, "to").lower()
    if way:
        now, step = float(_attr(fan, "percentage") or 0), float(_attr(fan, "percentage_step") or 25)
        pct = round(now + (max(step, 20) if way == "up" else -max(step, 20)))
        pct = max(1, min(100, pct)) if now else 33 if way == "up" else 0
        if not pct:
            return None   # down, and it's off
    else:
        pct = _SPEED.get(to) or int(re.sub(r"\D", "", to) or 0)
        if pct > 100:
            return None
    name = clarify.label(fan)
    name = name if re.search(r"\bfan\b", name, re.I) else f"{name} fan"
    return _do(fan["entity_id"], "set_percentage", f"Done, the {name} is at {pct}%." if pct else f"Done, the {name} is off.", percentage=pct)


def _arm(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | Question | None":
    """Which way is asked when it isn't said: set to away with someone in the house, it goes off. ("Set the alarm" is a clock.)"""
    from app.cortex.clarify import Option, Question

    panel = _one(siris, "alarm_control_panel")
    if panel is None or panel["state"].startswith("armed"):
        return None
    how = (m.group("how") or "").lower().replace("stay", "home")
    plans = {way: _do(panel["entity_id"], f"alarm_arm_{way}", f"Okay, the alarm is being set to {way}.") for way in ([how] if how else ["away", "home"])}
    if how:
        return plans[how]
    return Question([Option(way, p.tool, p.arguments, p.reply) for way, p in plans.items()], text="Set it to away, or to home?")


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9+]", "", text.lower())


def _source(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import clarify

    name, to = _group(m, "name"), _plain(_group(m, "to"))
    players = [s for s in _states(siris) if s["entity_id"].startswith("media_player.")]
    found = _tvs(players) if name.lower() in ("tv", "telly", "television") else clarify.matching(players, name, ("media_player",))
    fits = [(p, str(src)) for p in found for src in _attr(p, "source_list") or [] if _plain(str(src)) == to]
    if len(fits) != 1:
        return None
    player, source = fits[0]
    return _do(player["entity_id"], "select_source", f"Done, the {clarify.label(player)} is on {source}.", source=source)


def _tvs(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from app.cortex import clarify

    every = [p for p in players if _attr(p, "device_class") == "tv" or re.search(r"\b(?:tv|television|telly)\b", clarify.label(p), re.I)]
    on = [p for p in every if p["state"] in ("playing", "paused", "on", "idle")]
    return on if len(on) == 1 else every


def _tv(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import clarify
    from app.cortex.quick import QuickPlan

    found = _tvs([s for s in _states(siris) if s["entity_id"].startswith("media_player.")])
    if len(found) != 1 or siris.tools.get("home_assistant_media_control") is None:
        return None
    action = {"resume": "play"}.get(m.group("action").lower(), m.group("action").lower())
    done = {"play": "playing", "pause": "paused", "stop": "stopped", "mute": "muted", "unmute": "unmuted"}[action]
    return QuickPlan("home_assistant_media_control", {"player": found[0]["entity_id"], "action": action}, f"Done, the {clarify.label(found[0])} is {done}.")


def _heating(siris: "SirisAI", state: str) -> "QuickPlan | None":
    """"Turn the heating off", where there's one thermostat and nothing else called a heater."""
    from app.cortex import clarify

    heater = _one(siris, "climate")
    if heater is None:
        return None
    if state == "on":
        if heater["state"] != "off" or "heat" not in (_attr(heater, "hvac_modes") or []):
            return None
        return _do(heater["entity_id"], "set_hvac_mode", f"Done, the {clarify.label(heater)} is on, set to heat.", hvac_mode="heat")
    return _do(heater["entity_id"], "turn_off", f"Done, the {clarify.label(heater)} is off.")


# ---- lights ----

def _the_lights(siris: "SirisAI", name: str) -> list[dict[str, Any]]:
    from app.cortex import adjust, clarify

    name = name.strip().lower()
    if name in ("lights", "light"):   # the ones that are on, as "the lights" is nearly always the ones you can see
        lit = clarify.one_each([s for s in _states(siris) if s["entity_id"].startswith("light.") and s["state"] == "on"])
        return lit if len(lit) <= 8 else []
    return adjust._lights(siris, name)  # noqa: SLF001


def _call(targets: list[dict[str, Any]], service: str, reply: str, **data: Any) -> "QuickPlan":
    from app.cortex import adjust

    ids = [t["entity_id"] for t in targets]
    who, are = adjust._names(targets)  # noqa: SLF001
    return _do(ids[0] if len(ids) == 1 else ids, service, reply.format(who=who, are=are), **data)


def _mood(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import instant

    mood = m.group("mood").lower()
    if instant._own(siris, mood):  # noqa: SLF001 - your own scene for it
        return None
    targets = _the_lights(siris, m.group("name"))
    if not targets:
        return None
    pct, kelvin = _MOODS[mood]
    if all("color_temp" in (_attr(t, "supported_color_modes") or []) for t in targets):
        low = max(int(_attr(t, "min_color_temp_kelvin") or 2000) for t in targets)
        high = min(int(_attr(t, "max_color_temp_kelvin") or 6500) for t in targets)
        return _call(targets, "turn_on", f"Done, {{who}} {{are}} at {pct}%, a {'warm' if kelvin < 3500 else 'cool'} white.", brightness_pct=pct, color_temp_kelvin=max(low, min(high, kelvin)))
    return _call(targets, "turn_on", f"Done, {{who}} {{are}} at {pct}%.", brightness_pct=pct)


def _fade_parts(siris: "SirisAI", m: re.Match[str]) -> tuple[list[dict[str, Any]], int, int] | None:
    """(lights, percent to end at, seconds); None when it isn't a slow change."""
    if not (m.group("n") or m.group("slow") or m.group("slow2") or m.group("verb").lower() == "fade"):
        return None
    seconds = 10
    if m.group("n"):
        n = {"a": 1.0, "an": 1.0, "half an": 0.5}.get(m.group("n").lower()) or float(m.group("n"))
        seconds = round(n * {"s": 1, "m": 60, "h": 3600}[m.group("unit")[0].lower()])
    way = (m.group("way") or m.group("way2") or "").lower()
    targets = _the_lights(siris, m.group("name"))
    if not targets or not 1 <= seconds <= LONGEST:
        return None
    if m.group("pct"):
        pct = int(m.group("pct"))
    elif way in ("off", "out"):
        pct = 0
    elif way in ("on", "in", "up") or m.group("verb").lower() == "brighten":
        pct = 100
    elif way == "down" or m.group("verb").lower() == "dim":
        pct = 20
    else:
        pct = 0 if m.group("verb").lower() == "fade" else -1
    return (targets, pct, seconds) if 0 <= pct <= 100 else None


def _can_fade(targets: list[dict[str, Any]]) -> bool:
    return all(int(_attr(t, "supported_features") or 0) & 32 for t in targets)


def _length(seconds: int) -> str:
    n, word = (seconds, "second") if seconds < 60 else (round(seconds / 60), "minute") if seconds < 3600 else (round(seconds / 3600), "hour")
    return f"{n} {word}{'' if n == 1 else 's'}"


def _fade(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    parts = _fade_parts(siris, m)
    if parts is None or not _can_fade(parts[0]):
        return None
    targets, pct, seconds = parts
    if not pct:
        targets = [t for t in targets if t["state"] == "on"]
        return _call(targets, "turn_off", f"Okay, fading {{who}} out over {_length(seconds)}.", transition=seconds) if targets else None
    return _call(targets, "turn_on", f"Okay, fading {{who}} to {pct}% over {_length(seconds)}.", brightness_pct=pct, transition=seconds)


def _no_fade(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import adjust

    parts = _fade_parts(siris, m)
    if parts is None or _can_fade(parts[0]):
        return None
    who = adjust._names(parts[0])[0]  # noqa: SLF001
    return Instant([], lambda: f"{who[0].upper()}{who[1:]} {CANT_FADE}: Home Assistant says it only changes straight away." if len(parts[0]) == 1
                   else f"Not all of those lights can fade: {who}.")


def _no_colour(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Set the lounge to blue", when it can't: the model said it had."""
    from app.cortex import adjust, clarify

    targets = _the_lights(siris, m.group("name"))
    if len(targets) > 1 and any(set(_attr(t, "supported_color_modes") or []) & adjust._COLOUR_MODES for t in targets):  # noqa: SLF001
        return None
    plain = [t for t in targets if not set(_attr(t, "supported_color_modes") or []) & adjust._COLOUR_MODES]  # noqa: SLF001
    if not plain:
        return None
    names = [f"the {clarify.label(t)}" for t in plain]
    text = f"{_join(names)} can only do white." if all("color_temp" in (_attr(t, "supported_color_modes") or []) for t in plain) else f"{_join(names)} can't change colour."
    return Instant([], lambda: text[0].upper() + text[1:])


def colour_name(state: dict[str, Any]) -> str | None:
    if _attr(state, "color_mode") in ("color_temp", "white") or not _attr(state, "hs_color"):
        kelvin = _attr(state, "color_temp_kelvin")
        return None if not kelvin and _attr(state, "color_mode") != "white" and "color_temp" not in (_attr(state, "supported_color_modes") or []) else "white" if not kelvin else "a warm white" if kelvin < 3300 else "a neutral white" if kelvin < 4600 else "a cool white"
    hue, sat = (float(x) for x in _attr(state, "hs_color"))
    if sat < 12:
        return "white"
    names = ((15, "red"), (42, "orange"), (68, "yellow"), (160, "green"), (200, "turquoise"), (255, "blue"), (290, "purple"), (335, "pink"), (361, "red"))
    named = next(n for most, n in names if hue < most)
    return f"a pale {named}" if sat < 40 else named


def _colour_is(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    targets = _the_lights(siris, m.group("name"))
    if not 1 <= len(targets) <= 5:
        return None
    parts = [f"the {clarify.label(t)} is {'off' if t['state'] != 'on' else colour_name(t) or 'on, but it only does one colour'}" for t in targets]
    text = _join(parts)
    return Instant([], lambda: f"{text[0].upper()}{text[1:]}.")


def _bright_is(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import clarify

    targets = _the_lights(siris, _group(m, "name"))
    if not 1 <= len(targets) <= 5:
        return None

    def at(t: dict[str, Any]) -> str:
        level = _attr(t, "brightness")
        return "off" if t["state"] != "on" else f"at {max(1, round(level / 255 * 100))}%" if isinstance(level, (int, float)) else "on"

    text = _join([f"the {clarify.label(t)} is {at(t)}" for t in targets])
    return Instant([], lambda: f"{text[0].upper()}{text[1:]}.")


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """One plain thing to do, for app/cortex/quick.py."""
    from app.cortex import adjust
    from app.cortex.quick import QuickPlan

    if siris.tools.get(HA) is None:
        return None
    if _BACK.match(text):
        return QuickPlan("undo_last", {"which": "the lights"}, None) if siris.tools.get("undo_last") is not None else None
    if (m := _UNDO_THE.match(text)) and siris.tools.get("undo_last") is not None:
        from app.core import undo

        return QuickPlan("undo_last", {"which": m.group("what")}, None) if undo.find(siris, m.group("what")) is not None else None
    if m := _HEATING.match(text):
        return _heating(siris, _group(m, "s").lower())
    if m := _HEAT.match(text):
        return adjust._temperature(siris, m.group("name").lower(), to=float(m.group("deg")))  # noqa: SLF001
    if m := _WHITER.match(text):
        return adjust._whiter(siris, m.group("name").lower(), m.group("way").lower() == "warmer", m.group("bit") or "")  # noqa: SLF001
    if (m := _FLASH.match(text)) and (targets := _the_lights(siris, m.group("name"))):
        return _call(targets, "turn_on", "Okay, flashing {who}.", flash="long")
    shapes: list[tuple[re.Pattern[str], Any]] = [(_VACUUM, _vacuum), (_FAN, _fan), (_ARM, _arm), (_TV, _tv), (_MOOD, _mood), (_FADE, _fade), (_SOURCE, _source)]
    for shape, build in shapes:
        if (m := shape.match(text)) and (found := build(siris, m)) is not None:
            return found
    return None


# ---- questions ----

def _vacuum_is(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    robot = _one(siris, "vacuum")
    if robot is None:
        return None

    def say(now: Any) -> str:
        state = str(now.get("state"))
        doing = {"cleaning": "cleaning now", "docked": "on its dock", "returning": "on its way back to the dock", "paused": "paused", "idle": "stopped, off its dock", "error": "stuck, or something's wrong with it"}.get(state, state)
        level = (now.get("attributes") or {}).get("battery_level")
        return f"The vacuum is {doing}" + (f", at {level:g}% battery" if isinstance(level, (int, float)) else "") + "."

    return Instant([("home_assistant_get_state", {"entity_id": robot["entity_id"]})], say)


def _armed(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    panel = _one(siris, "alarm_control_panel")
    if panel is None:
        return None
    return Instant([("home_assistant_get_state", {"entity_id": panel["entity_id"]})], lambda now: _ARMED_AS.get(str(now.get("state")), f"The alarm says {str(now.get('state')).replace('_', ' ')}."))


def _open(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """What's open: every door, window and garage with a sensor, or only the windows, or only the doors."""
    from app.cortex import clarify, instant

    kind = _group(m, "kind").lower().rstrip("s")
    rows = []
    for s in clarify.states(siris):
        what, dc = s["entity_id"].split(".", 1)[0], _attr(s, "device_class")
        if what == "binary_sensor" and dc in instant._OPENINGS or what == "cover" and dc in ("garage", "door", "gate", "window"):  # noqa: SLF001
            is_window = dc == "window" or dc == "opening" and "window" in clarify.label(s).lower()
            if not kind or is_window == (kind == "window"):
                rows.append(s)
    if not rows:
        return Instant([], lambda: f"I can't tell: none of the {kind}s have a sensor in Home Assistant.") if kind else None
    ajar = [clarify.label(s) for s in rows if s.get("state") in ("on", "open", "opening")]
    silent = [clarify.label(s) for s in rows if s.get("state") in ("unavailable", "unknown")]
    unsure = f" I can't tell about {_some(silent)}." if silent else ""
    if ajar:
        return Instant([], lambda: f"Open: {_some(ajar, 8)}.{unsure}")
    what_ = f"{kind}s" if kind else "doors and windows"
    return Instant([], lambda: f"None of the {what_} with a sensor {'are' if kind else 'is'} open.{unsure}")


def _warm(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import instant

    asked = instant._INSIDE.match(f"how warm is it in the {m.group('room')}")  # noqa: SLF001
    return instant._inside(siris, asked) if asked else None  # noqa: SLF001


def _you_did(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.core import undo

    what = m.group("what")
    if siris.tools.get("undo_history") is None or undo.find(siris, what) is None:
        return None   # nothing that can be put back: the model can look through everything it did

    def say(found: Any) -> str:
        about = undo.find(siris, what)
        row = next((r for r in _rows(found.get("entries") if isinstance(found, dict) else found) if about is not None and r["number"] == about["number"]), None)
        if row is None:
            raise _Miss
        ago = row["minutes_ago"]
        return f"I {row['label']} {'just now' if ago < 1 else '1 minute ago' if ago == 1 else f'{ago} minutes ago'}. Say \"undo {'that' if row['number'] == 1 else 'the ' + what}\" to put it back."

    return Instant([("undo_history", {})], say)


# ---- notes ----

_NOTES = _rx(r"(?:read|show|find|get|open|what(?:'s| is| are| do) (?:in )?)(?: me)?(?: out)? ?(?:my |the )?notes? (?:about|on|for) (?:the |my )?(?P<what>[\w' \-]+?)|(?:what(?:'s| is)|read(?: me)?|show me) my (?P<last>last|latest|newest|most recent) note")


def _notes(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """What it was told, before the model goes through the longer notes."""
    from app.memory.service import _content_words

    if siris.tools.get("recall") is None:
        return None
    known = [str(r["content"]) for r in siris.memory.list_all()]
    if m.group("last"):
        return Instant([("recall", {"query": known[0]})], lambda _: f"Your last one: {known[0].rstrip('. ')}.") if known else None
    wanted = _content_words(m.group("what"))
    fits = [k for k in known if wanted and wanted <= _content_words(k)]
    if not 1 <= len(fits) <= 4 or getattr(siris, "second_brain", None) is not None:
        return None
    return Instant([("recall", {"query": m.group("what")})], lambda _: "You told me: " + " ".join(f.rstrip(". ") + "." for f in fits))


def _colour_shape() -> re.Pattern[str]:
    from app.cortex import adjust

    return adjust._COLOUR  # noqa: SLF001


SHAPES = [("vacuum", _VACUUM_IS, _vacuum_is), ("armed", _ARMED, _armed), ("open", _OPEN, _open), ("warm", _WARM, _warm), ("no colour", _colour_shape(), _no_colour), ("no fade", _FADE, _no_fade),
          ("colour is", _COLOUR_IS, _colour_is), ("bright is", _BRIGHT_IS, _bright_is), ("you did", _YOU_DID, _you_did), ("notes", _NOTES, _notes)]

__all__ = ["SHAPES", "command"]
