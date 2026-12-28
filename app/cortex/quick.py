"""Plain home commands without the model (SirisAI 4.6; scenes, media,
the thermostat, "undo that" and learned phrases in 5.0).

"Turn off the kitchen lights", "switch the fan on", "dim the lounge to 30%"
are the commonest things said to SirisAI and the slowest to answer: one or
more model calls to pick a tool and then write "Done". This recognises a
handful of exact shapes, finds the device, and runs the same
home_assistant_call_service tool the model would have (same audit log, same
check afterwards), in a fraction of the time. It also keeps those commands
working when the model is down.

It only acts when everything is clear-cut; anything else goes to the model
as before:

- the sentence is exactly one of the shapes below (nothing else in it, no
  "all", "every", "unless" or conditions; since 4.85.0 several joined with "and", and a time for them, are taken
  apart first by app/cortex/later.py);
- one light, switch or fan matches the name (an exact name wins; "the lounge lights" are all of them; when several
  fit it asks which, since 4.67);
- the call needs no confirmation (SIRISAI_HOME_ASSISTANT_NO_CONFIRM_DOMAINS).
  Locks, covers and alarms are never in the quick list at all.

Since 5.0 it also knows scenes ("movie time", "run the dinner scene"), media
("pause the lounge TV", "next song", "set the kitchen speaker volume to
30"), the thermostat ("set the heating to 21") and "undo that". And it
learns: a short request the model answered with the same single home action
three times becomes a quick command too (`learn`).

SIRISAI_QUICK_COMMANDS=false turns it off.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.cortex.clarify import Question

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex import later

DOMAINS = ("light", "switch", "fan")
_POLITE = r"(?:(?:please|hey siris|siris|ok siris)[, ]+)?"
_TAIL = r"(?:[, ]+please)?[.!]?"
_SHAPES = [
    re.compile(rf"^{_POLITE}(?:turn|switch|put) (?P<state>on|off) (?:the )?(?P<name>.+?){_TAIL}$", re.I),
    re.compile(rf"^{_POLITE}(?:turn|switch|put) (?:the )?(?P<name>.+?) (?P<state>on|off){_TAIL}$", re.I),
    re.compile(rf"^{_POLITE}(?:dim|set|turn|bring) (?:the )?(?P<name>.+?) (?:to|at|down to|up to) (?P<pct>\d{{1,3}}) ?(?:%|percent){_TAIL}$", re.I),
]
# Words that mean more than one plain command: leave those to the model.
_NOT_SIMPLE = re.compile(r"\b(and|except|but|other|others|rest of|all|every|everything|unless|until|when|if|then|after|before|in \d|for \d|at \d|o'clock|tomorrow|tonight)\b", re.I)
_FILLER = {"the", "my", "a", "please"}

logger = logging.getLogger(__name__)


@dataclass
class QuickCommand:
    name: str
    service: str
    data: dict[str, Any] = field(default_factory=dict)


def parse(text: str) -> QuickCommand | None:
    text = " ".join(text.strip().split())
    if not text or len(text) > 80 or _NOT_SIMPLE.search(text):
        return None
    for shape in _SHAPES:
        m = shape.match(text)
        if not m:
            continue
        name = " ".join(w for w in m.group("name").lower().split() if w not in _FILLER)
        if not name:
            return None
        if m.groupdict().get("pct"):
            pct = int(m.group("pct"))
            if not 0 <= pct <= 100:
                return None
            if pct == 0:
                return QuickCommand(name, "turn_off")
            return QuickCommand(name, "turn_on", {"brightness_pct": pct})
        return QuickCommand(name, f"turn_{m.group('state').lower()}")
    return None


def candidates(siris: "SirisAI", command: QuickCommand) -> list[dict[str, Any]]:
    """Every light, switch or fan the name fits (4.67); an exact name is the only one."""
    from app.cortex import clarify

    states, domains = clarify.states(siris), ("light",) if "brightness_pct" in command.data else DOMAINS
    if all(w in clarify._GENERIC for w in command.name.split()):  # noqa: SLF001 - "the lights": which room is the model's to work out
        return clarify.matching(states, command.name, domains, exact=True) if " " in command.name else []   # unless they're called "TV Lights"
    if "brightness_pct" not in command.data and (unit := clarify.aircon(states, command.name)):
        return unit
    return clarify.matching(states, command.name, domains)


def resolve(siris: "SirisAI", command: QuickCommand) -> tuple[str, str, str] | None:
    """(domain, entity_id, friendly name) when exactly one device matches, else None."""
    from app.plugins.builtin.home_assistant import _entity_name_matches

    tool = siris.tools.get("home_assistant_resolve_entity")
    client = getattr(tool, "_client", None)
    if client is None:
        return None
    domains = ("light",) if "brightness_pct" in command.data else DOMAINS
    words = command.name.split()
    matches = []
    for state in client.list_states():
        domain = state["entity_id"].split(".", 1)[0]
        if domain not in domains:
            continue
        friendly = (state.get("attributes") or {}).get("friendly_name", "")
        if _entity_name_matches(words, f"{state['entity_id']} {friendly}".lower()):
            matches.append((domain, state["entity_id"], friendly or state["entity_id"]))
    if len(matches) != 1:
        return None
    return matches[0]


_SCENE = re.compile(rf"^{_POLITE}(?:(?:run|activate|start|set|put on|do) (?:the )?(?P<a>.+?)(?: scene| mode)?|(?P<b>.+? (?:time|mode)))(?: please)?[.!]?$", re.I)
_MEDIA = re.compile(rf"^{_POLITE}(?P<action>pause|play|resume|stop|mute|unmute) (?:the )?(?P<player>.+?){_TAIL}$", re.I)
_SKIP = re.compile(rf"^{_POLITE}(?P<action>next|skip|previous)(?: (?:track|song))?(?: on (?:the )?(?P<player>.+?))?{_TAIL}$", re.I)
_VOLUME = re.compile(rf"^{_POLITE}(?:set|turn) (?:the )?(?:volume (?:on|of) (?:the )?(?P<p1>.+?)|(?P<p2>.+?) volume) to (?P<pct>\d{{1,3}}) ?(?:%|percent)?{_TAIL}$", re.I)
_CLIMATE = re.compile(rf"^{_POLITE}set (?:the )?(?:heat|heating|heater|thermostat|aircon|air con|ac|a/c|temperature)(?: in (?:the )?(?P<room>.+?))? to (?P<deg>\d{{2}}(?:\.5)?)(?: ?(?:degrees|°c?|c))?{_TAIL}$", re.I)
_UNDO = re.compile(rf"^{_POLITE}(?:undo(?: that| it| the last (?:thing|one))?|take (?:that|it) back|put (?:that|it) back)[.!]?$", re.I)
_NOT_THAT = re.compile(r"^(?:(?:oh |wait,? |hang on,? |sorry,? )*(?:actually,? )?(?:no|don't)(?:,? (?:wait|actually|don't(?: do that)?|not that|leave it|never ?mind))+|(?:actually|wait|oh),? (?:no|don't)|(?:no,? )?(?:put|change|turn) (?:it|that) back(?: (?:how|the way) it was)?)[.!]?$", re.I)
LEARNABLE = {"home_assistant_call_service", "home_assistant_media_control", "run_scene"}
LEARNED_KEY = "quick:learned"
LEARN_AFTER = 3
MOST_TOGETHER = 8   # "the lounge lights": this many at once, at most


@dataclass
class QuickPlan:
    tool: str
    arguments: dict[str, Any]
    reply: str | None  # None: the tool's own result says it (undo)


def told(reply: str, output: Any) -> str:
    """The reply, and anything the reminder's own answer has to add: "Tick it off each time" (app/reminders/apple.py)."""
    note = output.get("note") if isinstance(output, dict) and "due_at" in output else None
    return f"{reply} {note}" if note else reply


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s%]", " ", text.lower()).split())


def _client(siris: "SirisAI") -> Any:
    return getattr(siris.tools.get("home_assistant_resolve_entity"), "_client", None)


def _one(siris: "SirisAI", domain: str, name: str) -> tuple[str, str] | None:
    """(entity_id, friendly name) of the one entity in `domain` matching `name`."""
    from app.plugins.builtin.home_assistant import _entity_name_matches

    client = _client(siris)
    if client is None:
        return None
    states = client.list_states(domain=domain)
    words = [w for w in name.lower().split() if w not in _FILLER]
    found = [s for s in states if not words or _entity_name_matches(words, f"{s['entity_id']} {(s.get('attributes') or {}).get('friendly_name', '')}".lower())]
    if len(found) != 1:
        return None
    return found[0]["entity_id"], (found[0].get("attributes") or {}).get("friendly_name") or found[0]["entity_id"].split(".", 1)[1].replace("_", " ")


def _device(siris: "SirisAI", text: str) -> QuickPlan | Question | None:
    from app.cortex import clarify

    command = parse(text)
    if command is None:
        return None
    found = candidates(siris, command)
    if len(found) > 1 and clarify.plural_lights(command.name, found) and len(found) <= MOST_TOGETHER:
        names = [clarify.label(s) for s in found]
        said = f"at {command.data['brightness_pct']}%" if command.data else command.service.removeprefix("turn_")
        return QuickPlan("home_assistant_call_service", {
            "domain": "light", "service": command.service, "entity_id": [s["entity_id"] for s in found],
            **({"service_data": command.data} if command.data else {})}, f"Done, the {', '.join(names[:-1])} and {names[-1]} are {said}.")
    if not found and "brightness_pct" not in command.data:
        found = _others(siris, command)
    player = siris.tools.get("home_assistant_media_control") is not None   # it never needs an OK
    plans = [QuickPlan("home_assistant_media_control", {"player": s["entity_id"], "action": command.service.removeprefix("turn_")},
                       f"Done, the {clarify.label(s)} {clarify.is_are(clarify.label(s))} {command.service.removeprefix('turn_')}.")
             if player and s["entity_id"].startswith("media_player.") else _switch(command, s["entity_id"], clarify.label(s)) for s in found]
    if len(plans) == 1:
        return plans[0]
    if 2 <= len(plans) <= clarify.MOST:   # 4.67: it went to the model, which picked one
        return Question([clarify.Option(clarify.label(s), p.tool, p.arguments, p.reply) for s, p in zip(found, plans, strict=True)], phrase=text)
    return None


_A_TV = re.compile(r"\b(?:tv|television|oled|qled)\b", re.I)


def _others(siris: "SirisAI", command: QuickCommand) -> list[dict[str, Any]]:
    """A TV, a speaker or an air conditioner to turn on or off (4.85.0), and "the heater" or "the TV" when there's only one."""
    from app.cortex import clarify

    words = command.name.split()
    here = [s for s in clarify.states(siris) if s.get("state") not in ("unavailable", "unknown")]
    if all(w in clarify._GENERIC for w in words):  # noqa: SLF001
        if any(w.endswith("s") for w in words):
            return []
        if words[-1] in ("tv", "tvs"):   # the lights behind it are called TV too
            return [s for s in here if s["entity_id"].startswith("media_player.") and _A_TV.search(clarify.label(s))]
        found = clarify.matching(here, command.name, (*DOMAINS, "media_player", "climate"))
        if len(found) > 1 and words[-1] in ("heater", "heating", "fan"):   # 4.106.0: which one, instead of the model picking
            if command.service == "turn_off" and (on := [s for s in found if s["state"] not in ("off", "idle", "standby")]):
                found = on
            return found if len(found) <= clarify.MOST else []
        return found if len(found) == 1 else []
    return clarify.matching(here, command.name, ("media_player", "climate"))


def _switch(command: QuickCommand, entity_id: str, label: str) -> QuickPlan:
    from app.cortex import clarify

    arguments: dict[str, Any] = {"domain": entity_id.split(".", 1)[0], "service": command.service, "entity_id": entity_id}
    if command.data:
        arguments["service_data"] = command.data
    are = clarify.is_are(label)
    if "brightness_pct" in command.data:
        return QuickPlan("home_assistant_call_service", arguments, f"Done, the {label} {are} at {command.data['brightness_pct']}%.")
    return QuickPlan("home_assistant_call_service", arguments, f"Done, the {label} {are} {command.service.removeprefix('turn_')}.")


def _switched_too(siris: "SirisAI", found: QuickPlan) -> "later.Several | QuickPlan":
    """"All the lights" to Home Assistant leaves on the ones that are on a switch."""
    from app.cortex import clarify, later

    if (found.arguments.get("domain"), found.arguments.get("service"), found.arguments.get("entity_id")) != ("light", "turn_off", "all"):
        return found
    more = [s["entity_id"] for s in clarify.lit(clarify.states(siris)) if s["entity_id"].startswith("switch.")]
    return later.Several([found, *(QuickPlan("home_assistant_call_service", {"domain": "switch", "service": "turn_off", "entity_id": e}, None) for e in more)], found.reply or "Done.") if more else found


def _all_lights(siris: "SirisAI", text: str) -> QuickPlan | None:
    """"Turn off all the lights" (4.67): Home Assistant's own "all"."""
    from app.cortex import instant

    if siris.tools.get("home_assistant_call_service") is None:
        return None
    if not instant.all_lights_off(text) and not re.match(r"^lights out$", text, re.I):
        return None
    return QuickPlan("home_assistant_call_service", {"domain": "light", "service": "turn_off", "entity_id": "all"}, "Done, all the lights are off.")


def _scene(siris: "SirisAI", text: str) -> QuickPlan | None:
    m = _SCENE.match(text)
    if not m:
        return None
    name = _norm(m.group("a") or m.group("b") or "")
    bare = re.sub(r" (?:scene|mode|time)$", "", name)
    if bare in ("a", "an", "the", "my", "it", "that"):   # 4.105.0: "set a time for 10 minutes" put the movie scene on
        return None
    for scene in siris.scenes.list_scenes():
        if _norm(scene["name"]) in (name, bare) and siris.tools.get("run_scene") is not None:
            return QuickPlan("run_scene", {"scene_id": scene["id"]}, f"Done, {scene['name']} is on.")
    found = _one(siris, "scene", bare) if bare else None
    if found:
        return QuickPlan("home_assistant_call_service", {"domain": "scene", "service": "turn_on", "entity_id": found[0]}, f"Done, {found[1]} is on.")
    return None


def _by_kind(siris: "SirisAI", name: str) -> tuple[str, str] | None:
    """"The living room tv" (4.118.0), when it's called something else."""
    from app.cortex import adjust, clarify

    player = adjust._player(siris, name.lower()) if re.search(r"\b(?:tv|telly|television)$", name, re.I) else None  # noqa: SLF001
    return (player["entity_id"], clarify.label(player)) if player else None


def _media(siris: "SirisAI", text: str) -> QuickPlan | None:
    if siris.tools.get("home_assistant_media_control") is None:
        return None
    m = _MEDIA.match(text)
    if m:
        action = {"resume": "play"}.get(m.group("action").lower(), m.group("action").lower())
        found = _one(siris, "media_player", m.group("player")) or _by_kind(siris, m.group("player"))
        if found:
            words = {"play": "playing", "pause": "paused", "stop": "stopped", "mute": "muted", "unmute": "unmuted"}[action]
            return QuickPlan("home_assistant_media_control", {"player": found[0], "action": action}, f"Done, the {found[1]} is {words}.")
        return None
    m = _SKIP.match(text)
    if m:
        action = "previous" if m.group("action").lower() == "previous" else "next"
        found = _one(siris, "media_player", m.group("player") or "")
        if found:
            return QuickPlan("home_assistant_media_control", {"player": found[0], "action": action}, f"Done, {action} on the {found[1]}.")
        return None
    m = _VOLUME.match(text)
    if m and 0 <= int(m.group("pct")) <= 100:
        found = _one(siris, "media_player", m.group("p1") or m.group("p2") or "")
        if found:
            return QuickPlan("home_assistant_media_control", {"player": found[0], "action": "volume", "volume_percent": int(m.group("pct"))},
                             f"Done, the {found[1]} is at {int(m.group('pct'))}% volume.")
    return None


def _climate(siris: "SirisAI", text: str) -> QuickPlan | None:
    m = _CLIMATE.match(text)
    if not m:
        return None
    degrees = float(m.group("deg"))
    if not 10 <= degrees <= 32:
        return None
    found = _one(siris, "climate", m.group("room") or "")
    if not found:
        return None
    shown = f"{degrees:g}"
    return QuickPlan("home_assistant_call_service", {"domain": "climate", "service": "set_temperature", "entity_id": found[0],
                                                     "service_data": {"temperature": degrees}}, f"Done, the {found[1]} is set to {shown}°.")


def _learned(siris: "SirisAI", text: str) -> QuickPlan | None:
    entry = (siris.state.get(LEARNED_KEY) or {}).get(_norm(text))
    if entry and entry.get("count", 0) >= LEARN_AFTER and entry.get("tool") in LEARNABLE:
        return QuickPlan(entry["tool"], entry["arguments"], "Done.")
    return None


def learn(siris: "SirisAI", text: str, tool: str, arguments: dict[str, Any]) -> None:
    """Remember a short request the model answered with one home action.
    The same words getting the same action LEARN_AFTER times makes it a
    quick command; different arguments start the count again."""
    from app.cortex import here

    phrase = _norm(text)
    if here.depends(text):   # 4.96.0: "lights off" in the lounge isn't what it means in the kitchen
        return
    if tool not in LEARNABLE or not phrase or len(phrase) > 60 or _NOT_SIMPLE.search(phrase):
        return
    learned = dict(siris.state.get(LEARNED_KEY) or {})
    entry = learned.get(phrase)
    if entry and entry.get("tool") == tool and entry.get("arguments") == arguments:
        entry = {**entry, "count": entry.get("count", 0) + 1}
    else:
        entry = {"tool": tool, "arguments": arguments, "count": 1}
    learned[phrase] = entry
    if len(learned) > 200:
        learned = dict(sorted(learned.items(), key=lambda kv: -kv[1].get("count", 0))[:200])
    siris.state.set(LEARNED_KEY, learned)


_GYM_LAST = re.compile(
    rf"^{_POLITE}what (?:did|weight did|weights did) i (?:lift|do|use|have|get|put)(?: last time)? (?:on|for|with) (?:the |my )?"
    rf"(?P<a>[a-z][a-z \-]{{1,40}}?)(?: last time| last session)?\??$"
    rf"|^{_POLITE}(?:what was|what's) my last (?P<b>[a-z][a-z \-]{{1,40}}?)(?: session| workout)?\??$", re.I)


_REST = re.compile(rf"^{_POLITE}(?:start (?:a |the )?|set (?:a )?)?(?:(?P<n>\d{{1,3}}|a|one|two|three|four|five)[ -](?P<unit>minutes?|mins?|seconds?|secs?) "
                   rf"rest(?: timer)?|rest (?:for )?(?P<n2>\d{{1,3}}) ?(?P<unit2>minutes?|mins?|seconds?|secs?|s)){_TAIL}$", re.I)
_WORDS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def _rest(siris: "SirisAI", text: str) -> QuickPlan | None:
    """6.58: "start a 2-minute rest" without the model."""
    m = _REST.match(text)
    if not m or siris.tools.get("gym_rest_timer") is None:
        return None
    n, unit = (m.group("n"), m.group("unit")) if m.group("n") else (m.group("n2"), m.group("unit2"))
    amount = _WORDS.get(n.lower(), None) if not n.isdigit() else int(n)
    if not amount:
        return None
    seconds = amount * 60 if unit.lower().startswith("m") else amount
    return QuickPlan("gym_rest_timer", {"seconds": seconds}, None)


def _gym_last(siris: "SirisAI", text: str) -> QuickPlan | None:
    """6.38: mid-workout, "what did I lift last time on incline press?" without the model."""
    m = _GYM_LAST.match(text)
    if not m or siris.tools.get("gym_sessions") is None:
        return None
    exercise = (m.group("a") or m.group("b") or "").strip()
    words = set(exercise.lower().split())
    if exercise in ("", "it", "that", "this") or words & {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
                                                          "sunday", "today", "yesterday", "week", "weekend", "month", "gym"}:
        return None  # a day, not an exercise: that's gym_sessions with the model
    return QuickPlan("gym_sessions", {"exercise": exercise, "last_time": True}, None)


_BRIEF = re.compile(
    rf"^{_POLITE}(?:brief me|(?:give me |read me |what'?s |what is )?(?:a |my |the |today'?s )?(?:daily |morning |quick )?"
    rf"(?:brief|briefing|rundown)|what'?s my day(?: look(?:ing)? like)?|how'?s my day looking){_TAIL}$", re.I)


def _brief(siris: "SirisAI", text: str) -> QuickPlan | None:
    """4.31.0: "brief me" reads the brief kept ready (app/voice/brief_cache.py), no model."""
    from app.cortex import instant

    if siris.tools.get("brief_me") is None:
        return None
    if re.match(r"^(?:good )?morning$", text, re.I):   # 4.96.0, unless you have a scene or protocol for it
        early = 4 <= instant._now(siris).hour < 12 and not instant._own(siris, "morning", "good_morning")  # noqa: SLF001
        return QuickPlan("brief_me", {}, None) if early else None
    if not _BRIEF.match(text.rstrip("?")):
        return None
    return QuickPlan("brief_me", {}, None)


def _allowed(siris: "SirisAI", found: QuickPlan, excluded: set[str]) -> bool:
    from app.plugins.base import ToolPermission

    tool = siris.tools.get(found.tool)
    if tool is None or found.tool in excluded:
        return False
    if found.tool == "do_later":   # what waits has to be allowed too
        return _allowed(siris, QuickPlan(found.arguments["tool_name"], found.arguments["arguments"], None), excluded)
    if found.tool == "when_happens" and not all(_allowed(siris, QuickPlan(s["tool"], s["arguments"], None), excluded) for s in found.arguments.get("do") or []):
        return False
    return not (tool.permission is ToolPermission.CONFIRM_REQUIRED and tool.needs_confirmation(found.arguments))


def _adjust(siris: "SirisAI", text: str) -> QuickPlan | Question | None:
    from app.cortex import adjust

    return adjust.plan(siris, text)


_DISMISS = re.compile(r"^(?:dismiss|ignore|clear|acknowledge|got) (?:it|that|that one|(?:the |number )?(?P<which>first|second|third|fourth|fifth|sixth|seventh|eighth|last|[1-8])(?: one)?)$", re.I)


_LOUDER = re.compile(r"^(?:turn|put) (?:it|that|this) (?P<way>up|down)(?P<bit> a (?:little )?(?:bit|little|touch|notch)| a lot)?$", re.I)


_LOCK_UP = re.compile(r"^lock (?:up(?: (?:the )?(?:house|home|place))?|(?:the )?house(?: up)?|everything(?: up)?|(?:all )?(?:of )?(?:the )?doors)$", re.I)


def _lock_up(siris: "SirisAI", text: str) -> QuickPlan | None:
    """"Lock up" (4.94.0): every lock that isn't, in one go; what's open is said, since a lock can't shut it. With
    nothing to lock, app/cortex/instant.py says how things are."""
    from app.cortex import clarify, instant

    if not _LOCK_UP.match(text) or siris.tools.get("home_assistant_call_service") is None:
        return None
    states = clarify.states(siris)
    loose = [s for s in states if s["entity_id"].startswith("lock.") and s.get("state") == "unlocked"]
    if not loose:
        return None
    ajar = [clarify.label(s) for s in states if (s["entity_id"].startswith("cover.") and s.get("state") == "open" and (s.get("attributes") or {}).get("device_class") in ("garage", "door", "gate"))
            or (s["entity_id"].startswith("binary_sensor.") and s.get("state") == "on" and (s.get("attributes") or {}).get("device_class") in instant._OPENINGS)]  # noqa: SLF001
    names = [f"the {clarify.label(s)}" for s in loose]
    ids = [s["entity_id"] for s in loose]
    reply = f"Done, {instant._join(names)} {'are' if len(names) > 1 else 'is'} locked." + (f" Still open: {instant._some(ajar)}." if ajar else "")  # noqa: SLF001
    return QuickPlan("home_assistant_call_service", {"domain": "lock", "service": "lock", "entity_id": ids[0] if len(ids) == 1 else ids}, reply)


def _attention(siris: "SirisAI", conversation_id: str | None, text: str) -> QuickPlan | None:
    """"Dismiss the second one", straight after the list was read out (4.88.0)."""
    from app.plugins.builtin import attention_voice

    m = _DISMISS.match(text)
    if m is None or not conversation_id or siris.tools.get("attention_act") is None:
        return None
    last = next((t["tool_name"] for t in reversed(siris.conversation.get_messages(conversation_id)[-8:]) if t["role"] == "tool"), None)
    shown = siris.state.get(attention_voice.LAST_KEY) or []
    which = (m.group("which") or "").lower()
    if last not in ("attention_summary", "attention_act") or not shown or (not which and len(shown) != 1):
        return None
    number = int(which) if which.isdigit() else len(shown) if which == "last" else attention_voice._ORDINALS.index(which) + 1 if which else 1  # noqa: SLF001
    if number > len(shown):
        return None
    return QuickPlan("attention_act", {"number": number, "action": "acknowledge" if text.lower().startswith(("ack", "got")) else "dismiss"}, "Okay, that's gone.")


def _asks(siris: "SirisAI", found: QuickPlan, excluded: set[str]) -> bool:
    """One thing in the house that needs an OK (4.87.0): the right one is named and the question asked, without
    the model choosing it. It still waits for the OK, exactly as when the model asks."""
    return found.tool in ("home_assistant_call_service", "schedule_for_cheap_energy", "home_assistant_clear_todo_list", "home_assistant_create_automation", "accept_habit_suggestion", "home_assistant_delete_automation", "schedule_move",
                          "docker_restart_container",
                          "docker_update_containers", "radarr_add_movie", "sonarr_add_series", "unifi_block_client", "unifi_unblock_client", "radarr_remove_queue_item", "sonarr_remove_queue_item", "phone_message") and siris.tools.get(found.tool) is not None and found.tool not in excluded


def _single(siris: "SirisAI", text: str) -> QuickPlan | Question | None:
    """One plain command."""
    from app.cortex import around, comforts, devices, facts, here, phones, premises, screens, scripts, shelf

    text = re.sub(r"^(open|close|shut) all (?:of )?(?:the |my )?(?=[\w' ]*(?:blinds|curtains|shades|shutters)$)", r"\1 the ", text, flags=re.I)   # 4.109.0
    text = re.sub(r"^((?:turn|switch|put) (?:on|off)) all (?:of )?(?:the |my )?(lights? (?:upstairs|downstairs))$", r"\1 the \2", text, flags=re.I)   # 4.118.0
    text = re.sub(r"^(?:turn|switch) on (?P<n>.+?) (?:to|at) (?P<p>\d{1,3} ?(?:%|percent))$", r"set \g<n> to \g<p>", text, flags=re.I)   # 4.111.0
    for attempt in (_learned, _all_lights, _brief, _rest, _gym_last, here.room_lights, _device, _scene, _media, _climate, _adjust):
        if attempt not in (_learned, _all_lights) and _NOT_SIMPLE.search(text):
            break
        found = attempt(siris, text)
        if found is not None:
            return found
    return facts.command(siris, text) or around.command(siris, text) or premises.command(siris, text) or shelf.command(siris, text) or scripts.command(siris, text) or screens.command(siris, text) or phones.command(siris, text) or comforts.command(siris, text) or devices.command(siris, text)   # 4.98.0, 4.104.0, 4.105.0


_NO_HALF = re.compile(r"\bat (?P<h>\d{1,2})(?P<m>[:.][0-5]\d)?(?: ?o'?clock)?(?! ?(?:am|pm|a\.m|p\.m|%|percent|degrees)|[\d:.])", re.I)


def _am_or_pm(text: str, understood: Any) -> Question | None:
    """"At 7 tomorrow, turn on the kitchen light" (4.96.0): morning or evening? It went to the model, which picked one."""
    from app.cortex import clarify

    m = _NO_HALF.search(text)
    if m is None or not 1 <= int(m.group("h")) <= 11 or not re.search(r"\b(?:tomorrow|every|always|daily|weekdays|weekends|\w+days)\b", text, re.I) \
            or re.search(r"\b(?:morning|afternoon|evening|night|nightly)\b", text, re.I):
        return None
    hour = int(m.group("h"))
    clock_ = f"{hour}{(m.group('m') or '').replace('.', ':')}"
    options = []
    for half, part in (("am", "in the morning"), ("pm", "at night" if hour >= 8 else "in the evening" if hour >= 5 else "in the afternoon")):
        found = understood(f"{text[:m.start()]}at {clock_} {half}{text[m.end():]}")
        if not isinstance(found, QuickPlan):
            return None
        options.append(clarify.Option(f"{clock_}{half} {part}", found.tool, found.arguments, found.reply))
    return Question(options, text=f"{clock_} in the morning or {clock_} {part}?")


def _diary(siris: "SirisAI", text: str, conversation_id: str | None) -> "QuickPlan | Question | None":
    from app.cortex import diary

    try:
        return diary.plan(siris, text, conversation_id)
    except Exception:  # noqa: BLE001 - the calendar isn't answering: the rest is still understood
        logger.info("The calendar couldn't be read for a change", exc_info=True)
        return None


def _just_did(siris: "SirisAI", conversation_id: str | None) -> bool:
    """Something was done here in the last minute and a half, and nothing has been asked since: "actually, no" means that (NEXT_VERSION)."""
    from app.core import undo
    from app.cortex.instant import _last_said

    entry, said = undo.last(siris), _last_said(siris, conversation_id)
    if not (entry and said and conversation_id) or said.rstrip().endswith("?") or entry["label"].startswith("planned to"):   # a plan is called off in its own words
        return False
    asked = [m for m in siris.conversation.get_messages(conversation_id)[-12:] if m["role"] == "user"]   # the last is this one, once it's kept
    was = asked[-2 if len(asked) > 1 and _NOT_THAT.match(str(asked[-1].get("content") or "").strip()) else -1] if asked else None
    if was is None or datetime.fromisoformat(was["created_at"]).replace(tzinfo=UTC) > datetime.fromisoformat(entry["at"]):   # that was something since
        return False
    return datetime.now(UTC) - datetime.fromisoformat(entry["at"]) <= timedelta(seconds=90)


def plan(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | later.Several | Question | None":
    """What to do for `text`, a question back, or None for the model. "Actually, no" that nothing else has a use for puts back
    what was just done (NEXT_VERSION)."""
    found = _plan(siris, text, conversation_id)
    if found is None and siris.settings.quick_commands and _NOT_THAT.match(text.strip()) and siris.tools.get("undo_last") is not None and _just_did(siris, conversation_id):
        return QuickPlan("undo_last", {}, None)
    return found


def _plan(siris: "SirisAI", text: str, conversation_id: str | None = None) -> "QuickPlan | later.Several | Question | None":
    """The tool call for a quick command, and what to say once done; several of them (4.85.0, app/cortex/later.py); a
    question when two or more things fit (4.67, app/cortex/clarify.py); or None to leave the message to the model."""
    from app.cortex import anchored, around, carry_on, change, comforts, cooking, corrected, counting, errands, everyday, followed, here, instant, jot, kept, later, learned, mine, odds, own_lists, owing, places, plans, presents, rooms, schedules, shopping, spaces, spoken, tasks, taught, that, warming, whenever

    if not siris.settings.quick_commands:
        return None
    text = raw = " ".join(text.strip().split())
    if text and len(text) <= 500 and (lesson := taught.command(siris, spoken.apostrophes(text), lambda words: plan(siris, words) is not None or instant.match(siris, words) is not None)) is not None:
        hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
        return lesson if _allowed(siris, lesson, hidden) else None   # 4.98.0: "when I say movie time, ..."
    if not text or len(text) > 160:
        return None
    if _UNDO.match(text):
        return QuickPlan("undo_last", {}, None) if siris.tools.get("undo_last") is not None else None
    excluded = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    try:
        if (step := cooking.command(siris, text) or cooking.command(siris, spoken.tidy(text))) is not None:   # 4.127.0: "next", with a recipe open
            return step if not ({o.tool for o in step.options} if isinstance(step, Question) else {step.tool}) & excluded else None
        if (present := presents.command(siris, text)) is not None:   # 4.133.0: "gift idea for Jo: a cookbook", "add the usual"
            return present if all(_allowed(siris, s, excluded) for s in (present.steps if isinstance(present, later.Several) else [present])) else None
        if (born := odds.command(siris, text)) is not None:
            return born if _allowed(siris, born, excluded) else None
        if (counted := counting.command(siris, text, conversation_id) or counting.command(siris, spoken.tidy(text), conversation_id)) is not None:   # 4.134.0: "I did 30 push ups"
            return counted if _allowed(siris, counted, excluded) else None
        if (shopped := shopping.command(siris, text, conversation_id) or shopping.command(siris, spoken.tidy(text), conversation_id)) is not None:   # 4.136.0: "I'm at the shops"
            return shopped if all(_allowed(siris, step, excluded) for step in getattr(shopped, "steps", [shopped])) else None
        if (listed := own_lists.command(siris, text, conversation_id) or own_lists.command(siris, spoken.tidy(text), conversation_id)) is not None:   # 4.128.0: "add sunscreen to the packing list"
            return listed if listed.tool not in excluded else None
        if (saved := places.command(siris, spoken.tidy(text))) is not None:   # 4.129.0: "the gym is in Geelong"
            return saved if saved.tool not in excluded else None
        text = everyday.again(siris, spoken.tidy(text), conversation_id) or text
        text = carry_on.first(siris, conversation_id, text) or text   # 4.119.0: "stop it", straight after a timer
        text = that.filled(siris, conversation_id, text)   # 4.101.0: "remind me about the second one tomorrow"
        tidy = here.fill(spoken.tidy(text))   # 4.96.0: "in here" is the room you're in
        if here.room() is not None and (lights := here.bare(siris, spoken.command(tidy)) or here.bare(siris, tidy)):
            return None if "home_assistant_call_service" in excluded else lights
        moved = None if _learned(siris, text) else around.forget_it(siris, tidy, conversation_id) or that.command(siris, conversation_id, tidy, text) or change.plan(siris, tidy, conversation_id) or _diary(siris, tidy, conversation_id)   # 4.90.0: "make that 8 instead"
        if moved is not None:
            needs = {o.tool for o in moved.options} if isinstance(moved, Question) else {moved.tool}
            return None if needs & excluded else moved
        if (instead := corrected.plan(siris, tidy, conversation_id)) is not None:   # 4.99.0: "no, I meant the lounge lamp"
            return instead if all(_allowed(siris, s, excluded) for s in instead.steps) else None
        off = None if _learned(siris, text) else schedules.stop_telling(siris, tidy) or plans.plan(siris, tidy, conversation_id) or schedules.plan(siris, tidy)   # 4.95.0: "stop turning off the lounge lights every night"
        if off is not None:
            needs = {o.tool for o in off.options} if isinstance(off, Question) else {off.tool}
            return None if needs & excluded or any(siris.tools.get(t) is None for t in needs) else off
        if more := followed.command(siris, conversation_id, text):   # "and the lounge lamp"
            text = tidy = more
        said = spoken.with_it(siris, conversation_id, tidy)
        if spoken.unclear(said):   # "turn it off", and nothing to say what "it" is
            if (level := comforts.level(siris, said) or comforts.level(siris, text)) is not None and "home_assistant_call_service" not in excluded:   # 4.106.0: "make it brighter in here"
                return level
            louder = _LOUDER.match(said)   # 4.93.0: "turn it up" is whatever's playing
            sound = _adjust(siris, f"volume {louder.group('way')}{louder.group('bit') or ''}") if louder else None
            return sound if isinstance(sound, QuickPlan) and _allowed(siris, sound, excluded) else None

        def commands(words: str) -> Any:
            """One plain command, or several."""
            return _single(siris, spoken.command(words)) or later.plan(siris, words, lambda part: _single(siris, spoken.command(part)))

        from app.cortex import house_history

        # What it has learned, then in plain order (app/cortex/spoken.py), then as it was said, then a time or several things.
        found = _learned(siris, text) or here.all_but(siris, tidy) or here.bare(siris, spoken.command(tidy)) or here.bare(siris, tidy) or _attention(siris, conversation_id, tidy) or _lock_up(siris, tidy) or house_history.room_off(siris, tidy)
        for words in dict.fromkeys((spoken.command(said), said, text)):
            found = found or (_single(siris, words) if len(words) <= 80 and not spoken.unclear(words) else None)
        found = learned.command(siris, tidy) or found or schedules.tell(siris, tidy)   # 4.103.0: "tell me the weather every weekday at 7"
        found = found or whenever.plan(siris, tidy, commands)   # 4.94.0: "when Sam gets home..."
        found = found or anchored.shift(siris, tidy) or anchored.remind(siris, tidy) or anchored.plan(siris, tidy, commands) or warming.command(siris, tidy) or spaces.command(siris, tidy) or owing.command(siris, tidy) or tasks.command(siris, tidy, conversation_id) or kept.command(siris, tidy) or mine.command(siris, tidy, conversation_id) or comforts.timers(siris, tidy) or rooms.command(siris, tidy) or jot.plan(siris, tidy) or tasks.remind(siris, tidy) or comforts.when_cheap(siris, tidy, commands) or everyday.command(siris, tidy) or errands.plan(siris, tidy) or commands(said)
        if found is not None and conversation_id and said != tidy:   # 4.121.0: what "a bit dimmer" was, for "the kitchen too"
            carry_on.remember(siris, conversation_id, raw, spoken.command(said))
        found = found or _am_or_pm(tidy, lambda words: schedules.tell(siris, words) or whenever.plan(siris, words, commands) or commands(words))
        if found is None and instant.match(siris, tidy) is None:
            found = own_lists.told(siris, raw)   # "what goes on it?" was the question
        if isinstance(found, QuickPlan):
            found = _switched_too(siris, found)
        if isinstance(found, Question):
            return found if all(_allowed(siris, QuickPlan(o.tool, o.arguments, o.reply), excluded) or o.tool not in excluded and siris.tools.get(o.tool) is not None
                                and o.tool != "do_later" for o in found.options) else None
        if isinstance(found, QuickPlan) and _asks(siris, found, excluded):
            return found
        steps = found.steps if isinstance(found, later.Several) else [found] if found is not None else []
        return found if steps and all(_allowed(siris, s, excluded) for s in steps) else None
    except Exception:  # noqa: BLE001 - Home Assistant unreachable: let the model explain
        return None
