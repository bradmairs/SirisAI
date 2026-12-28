"""The small things you say around the house, without the model (4.106.0).

Timers on hold ("pause the timer", "cancel all my timers"), a TV skipped along ("go back 10 seconds"), "it's too loud", "it's too
bright", "brighter in here", "vacuum the kitchen", "run the dishwasher when power is cheap", "which container uses the most
memory?". And a straight answer where there's nothing to do: nothing to snooze, nothing playing in there, no way to make a call.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _clock, _join, _Miss, _now, _rx, _some

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

SEEK, CLEAN_AREA = 2, 16384   # Home Assistant's own feature flags for a player and a vacuum


def _states(siris: "SirisAI") -> list[dict[str, Any]]:
    from app.cortex import clarify

    return clarify.states(siris)


# ---- timers ----

_HOLD = re.compile(r"^(?:(?P<pause>pause|hold|freeze)|(?P<go>resume|unpause|un-pause|restart|start|continue|carry on with)) (?:the |my |that )?(?:(?P<what>[\w ]+?) )?timer(?P<again> again)?$", re.I)
_ALL = re.compile(r"^(?:cancel|stop|clear|delete|turn off|get rid of) (?:all (?:of )?(?:the |my )?|every |both (?:of )?(?:the |my )?|(?:the |my ))timers?(?P<s>)$|^(?:cancel|stop|clear|delete) (?:the |my )?timers$", re.I)
_DROP = re.compile(r"^(?:cancel|stop|clear|delete) (?:the |my |that )?(?:(?P<what>[\w ]+?) )?timer$", re.I)


def timers(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    from app.cortex import jot
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan
    from app.reminders import paused

    if "timer" not in text.lower() or siris.tools.get("timer_control") is None:
        return None
    if re.search(r"\btimers\b|\b(?:all|every|both)\b", text, re.I) and _ALL.match(text):
        going = paused.running(siris)
        if re.search(r"\bboth\b", text, re.I) and len(going) + len(paused.every(siris)) > 2:   # NEXT_VERSION: with three going, two of them were meant
            names = [paused.name_of(r["message"]) for r in going]
            return Question([Option(n, "cancel_reminder", {"reminder_id": r["id"]}, f"Okay, the {n} is cancelled.") for n, r in zip(names, going, strict=True)],
                            text=f"There are {len(names)} going: {', '.join(names[:-1])} and {names[-1]}. Which one shall I stop first?") if 2 <= len(names) <= 6 else None
        return QuickPlan("timer_control", {"action": "cancel_all"}, None)
    held = paused.every(siris)
    if (m := _DROP.match(text)) and held and not paused.running(siris):
        rows = jot._named(held, m.group("what") or "")  # noqa: SLF001
        return QuickPlan("timer_control", {"action": "cancel_all"}, None) if len(rows) == len(held) == 1 else None
    m = _HOLD.match(text)
    if m is None or (m.group("what") or "").lower().strip() in ("a", "an", "new", "rest", "sleep") or not m.group("pause") and not held:
        return None
    action = "pause" if m.group("pause") else "resume"
    rows = jot._named(paused.running(siris) if action == "pause" else held, m.group("what") or "")  # noqa: SLF001
    if not 1 <= len(rows) <= 5:
        return None
    if len(rows) == 1:
        return QuickPlan("timer_control", {"action": action, "reminder_id": rows[0]["id"]}, None)
    return Question([Option(paused.name_of(r["message"]), "timer_control", {"action": action, "reminder_id": r["id"]}) for r in rows])


_NO_TIMER = _rx(r"(?:pause|hold|freeze|resume|unpause|cancel|stop) (?:the |my )?(?:[\w ]+? )?timer")


def _no_timer(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.reminders import paused

    if siris.tools.get("timer_control") is None or re.search(r"\b(?:rest|sleep)\b", m.group(0), re.I):
        return None
    going, held = paused.running(siris), paused.every(siris)
    if not going and not held:
        return Instant([], lambda: "There's no timer running.")
    if re.match(r"\W*(?:resume|unpause)", m.group(0), re.I) and not held:
        return Instant([], lambda: "No timer is paused.")
    names = [paused.name_of(r["message"]) for r in going] + [f"{paused.name_of(p['message'])} (paused)" for p in held]
    return Instant([], lambda: f"I can't tell which timer you mean. There's {_some([f'the {n}' for n in names])}.")


def _no_snooze(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.plugins.builtin.reminders import SNOOZE_WITHIN

    if siris.tools.get("snooze_reminder") is None or not re.match(r"\W*(?:snooze|remind me again)", m.group(0), re.I) or siris.reminders.last_sent(datetime.now(UTC) - SNOOZE_WITHIN) is not None:
        return None
    return Instant([], lambda: "Nothing has gone off in the last six hours, so there's nothing to snooze.")


# ---- a TV or a speaker ----

_AMOUNT = r"(?P<n>\d{1,3}|an?|half an?|a few|one|two|three|five|ten|fifteen|twenty|thirty) ?-?(?P<unit>seconds?|secs?|minutes?|mins?|hour|s|m)"
_SEEK = re.compile(rf"^(?:(?P<fwd>(?:skip|go|jump|move)(?: it)?(?: forwards?| ahead| on)|fast[- ]?forward|skip)|(?P<back>(?:skip|go|jump|move|wind)(?: it)? back(?:wards?)?|rewind))(?: by)? {_AMOUNT}(?: (?:on|in) (?:the )?(?P<name>[\w' ]+?))?(?P<fwd2> forwards?| ahead)?$", re.I)
_NUMBERS = {"a": 1.0, "an": 1.0, "half a": 0.5, "half an": 0.5, "a few": 10.0, "one": 1.0, "two": 2.0, "three": 3.0, "five": 5.0, "ten": 10.0, "fifteen": 15.0, "twenty": 20.0, "thirty": 30.0}
_LOUD = re.compile(r"^(?:(?:it|that|this|the (?:music|tv|sound|volume))(?:'s| is) (?:way |far |a bit |a little |much |just )?too (?P<how>loud|quiet|soft)|i can't hear (?P<it>it|the tv|the music|this|the show|the movie))(?: in here)?$", re.I)


def _seek(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import adjust, clarify, jot
    from app.cortex.quick import QuickPlan

    player = adjust._player(siris, m.group("name") or "", ("playing", "paused"))  # noqa: SLF001
    if player is None or siris.tools.get("home_assistant_media_control") is None:
        return None
    more, n = player.get("attributes") or {}, m.group("n").lower()
    if not int(more.get("supported_features") or 0) & SEEK or more.get("media_position") is None:
        return None   # said by _no_seek
    seconds = (float(n) if n.isdigit() else _NUMBERS[n]) * {"s": 1, "m": 60, "h": 3600}[m.group("unit")[0].lower()]
    from datetime import timedelta

    said = jot.spoken(timedelta(seconds=seconds))
    return QuickPlan("home_assistant_media_control", {"player": player["entity_id"], "action": "seek", "seconds": -seconds if m.group("back") else seconds},
                     f"Done, {'back' if m.group('back') else 'on'} {said} on the {clarify.label(player)}.")


def _no_seek(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import adjust, clarify

    if siris.tools.get("home_assistant_media_control") is None:
        return None
    player = adjust._player(siris, m.group("name") or "", ("playing", "paused"))  # noqa: SLF001
    if player is None or player["state"] not in ("playing", "paused"):
        going = [s for s in _states(siris) if s["entity_id"].startswith("media_player.") and s["state"] in ("playing", "paused")]
        if len(going) > 1:
            return Instant([], lambda: f"Which one? {_join([clarify.label(s) for s in going[:4]])} are on. Say \"skip forward 30 seconds on the {clarify.label(going[0])}\".")
        return Instant([], lambda: "Nothing's playing.")
    return Instant([], lambda: f"The {clarify.label(player)} doesn't let me move forward or back in what it's playing.")


def _loud(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import adjust

    return adjust._volume(siris, "tv" if re.search(r"\btv\b", m.group(0), re.I) else "", (m.group("how") or "quiet").lower() != "loud", "")  # noqa: SLF001


_IN_ROOM = _rx(r"(?P<verb>pause|stop|turn off|mute|move|resume) (?:the )?(?:music|tunes|songs?|radio)(?: (?P<way>in|to|into) (?:the |my )?(?P<room>[\w' ]+?))?")


def _nothing_playing(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import around, clarify

    players = [s for s in _states(siris) if s["entity_id"].startswith("media_player.")]
    if not players or m.group("verb").lower() == "resume" or any(p["state"] in ("playing", "buffering") for p in players) and (m.group("way") or "").lower() != "in":
        return None
    if (m.group("way") or "").lower() == "in":
        speaker = around._speaker_in(siris, m.group("room"))  # noqa: SLF001
        if speaker is None or speaker["state"] in ("playing", "buffering"):
            return None
        return Instant([], lambda: f"Nothing's playing on the {clarify.label(speaker)}.")
    return Instant([], lambda: "Nothing's playing.")


_ENDS = _rx(r"how long (?:until|till|before|is left (?:on|of|in)|left (?:on|of|in))(?: the| this| my)? (?:movie|film|show|episode|programme|song|track|it)(?: (?:finishes|ends|is (?:over|finished|done)))?|(?:when|what time) (?:does|will|is) (?:the|this) (?:movie|film|show|episode|programme) (?:finish|end|be (?:over|finished)|over|going to (?:finish|end))|how much (?:of the (?:movie|film|show|episode) is left|is left of the (?:movie|film|show|episode))")


def _ends(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from datetime import timedelta

    from app.cortex import adjust, clarify, jot

    player = adjust._player(siris, "", ("playing", "paused"))  # noqa: SLF001
    more = (player or {}).get("attributes") or {}
    if player is None or player["state"] not in ("playing", "paused"):
        return Instant([], lambda: "Nothing's playing that I can see.") if any(s["entity_id"].startswith("media_player.") for s in _states(siris)) else None
    if not more.get("media_duration") or more.get("media_position") is None:
        return Instant([], lambda: f"The {clarify.label(player)} doesn't say how long is left.")
    place = float(more["media_position"])
    if player["state"] == "playing" and more.get("media_position_updated_at"):
        seen = datetime.fromisoformat(str(more["media_position_updated_at"]).replace("Z", "+00:00"))
        place += max(0.0, (datetime.now(UTC) - (seen if seen.tzinfo else seen.replace(tzinfo=UTC))).total_seconds())
    left = timedelta(seconds=max(0.0, float(more["media_duration"]) - place))
    title = more.get("media_series_title") or more.get("media_title")
    ends = f", so it finishes around {_clock(_now(siris) + left)}" if player["state"] == "playing" else " (it's paused)"
    return Instant([], lambda: f"{jot.spoken(left)[0].upper()}{jot.spoken(left)[1:]} left{f' of {title}' if title else ''}{ends}.")


_SUBTITLES = _rx(r"(?:turn|switch|put) (?:the )?(?:subtitles|captions) (?:on|off)|(?:turn|switch|put) (?:on|off) (?:the )?(?:subtitles|captions)")

# ---- lights ----

_LEVEL = re.compile(r"^(?:(?:it|that|this)(?:'s| is) (?:way |far |a bit |a little |much |just )?too (?P<too>bright|dim)|(?:(?:can you |could you )?make it )?(?:a (?:little )?(?:bit|little) |slightly |much )?(?P<way>brighter|dimmer|darker))(?: in (?:here|the (?P<room>[\w' ]+?)))?$", re.I)


def _level(siris: "SirisAI", m: re.Match[str]) -> "QuickPlan | Question | None":
    """The lights that are on in the room you're in, at one level. Not knowing the room, it asks which light."""
    from app.cortex import clarify, here
    from app.cortex.clarify import Option, Question

    if siris.tools.get("home_assistant_call_service") is None:
        return None
    place = m.group("room") or here.room()
    states = here.lights(siris, place) if place else [s for s in _states(siris) if s["entity_id"].startswith("light.")]
    lit = [s for s in clarify.one_each([s for s in states if s["state"] == "on"]) if (s.get("attributes") or {}).get("brightness") is not None]
    if not 1 <= len(lit) <= (8 if place else 5):
        return None
    if not place and len(lit) > 1:
        each = [(clarify.label(s), p) for s in lit if (p := _to(siris, [s], m)) is not None]
        names = [f"the {n}" for n, _ in each]
        return Question([Option(n, p.tool, p.arguments, p.reply) for n, p in each], text=f"Which one: {', '.join(names[:-1])}, {names[-1]}, or all of them?") if len(each) > 1 else None
    return _to(siris, lit, m)


def _to(siris: "SirisAI", lit: list[dict[str, Any]], m: re.Match[str]) -> "QuickPlan | None":
    from app.cortex import adjust

    usual = sum(float(s["attributes"]["brightness"]) for s in lit) / len(lit) / 2.55
    down = (m.group("too") or m.group("way")).lower() in ("bright", "dimmer", "darker")
    pct = max(5, min(100, round(usual * 0.6 if down else max(usual * 1.4, usual + 15))))
    if abs(pct - usual) < 1:
        return None
    who, are = adjust._names(lit)  # noqa: SLF001
    return adjust._call("light", "turn_on", lit, {"brightness_pct": pct}, f"Done, {who} {are} at {pct}%.")  # noqa: SLF001


def level(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    m = _LEVEL.match(text)
    return _level(siris, m) if m else None


def _none_lit(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import here

    place = m.group("room") or here.room()
    states = here.lights(siris, place) if place else [s for s in _states(siris) if s["entity_id"].startswith("light.")]
    if not states:
        return None
    lit = [s for s in states if s["state"] == "on"]
    where = f" in the {place}" if place else ""
    if not lit:
        return Instant([], lambda: f"No lights are on{where}.")
    if any((s.get("attributes") or {}).get("brightness") is not None for s in lit):
        return Instant([], lambda: f"A lot of lights are on. Say which room, such as \"make it {(m.group('way') or 'dimmer').lower()} in the lounge\".") if len(lit) > 5 and not place else Instant([], lambda: f"The lights{where} are already as {'low' if (m.group('too') or m.group('way')).lower() in ('bright', 'dimmer', 'darker') else 'bright'} as I'd take them.")
    return Instant([], lambda: f"The lights that are on{where} can only be on or off.")


def _warmer_shape() -> re.Pattern[str]:
    from app.cortex import adjust

    return adjust._WARMER  # noqa: SLF001


def _no_heat(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"Make the bedroom warmer", when what's there is off, or there's nothing to turn up."""
    from app.cortex import clarify, everyday, here

    name = next((v for k, v in m.groupdict().items() if k.startswith("name") and v), "").lower().strip()
    if not name or name == "it" or siris.tools.get("home_assistant_call_service") is None:
        return None
    heaters = [s for s in _states(siris) if s["entity_id"].startswith("climate.")]
    area = here.inside(siris, name)
    there = [h for h in heaters if h["entity_id"] in (area or set())] or clarify.matching(heaters, name, ("climate",))
    if not there and (area or here.lights(siris, name)):
        return Instant([], lambda: f"There's no heating or cooling I can control in the {name}.")
    felt = everyday._FEELS.match(f"i'm {'cold' if (m.group('way') or '').lower() in ('warmer', 'hotter') else 'hot'} in the {name}")  # noqa: SLF001
    return everyday._feels(siris, felt) if felt and len(there) == 1 else None  # noqa: SLF001


# ---- the vacuum, one room ----

_CLEAN = re.compile(r"^(?:(?:please )?(?:vacuum|hoover|clean)|(?:send|get) the (?:vacuum|robot|vac) to(?: (?:clean|do))?|(?:start|run) the (?:vacuum|robot|vac) in|get the (?:vacuum|robot|vac) to (?:clean|do)) (?:the |my )?(?P<rooms>[\w' ,]+?)(?: floors?)?$", re.I)


def _robot(siris: "SirisAI") -> dict[str, Any] | None:
    found = [s for s in _states(siris) if s["entity_id"].startswith("vacuum.")]
    return found[0] if len(found) == 1 else None


def _areas(siris: "SirisAI", said: str) -> tuple[list[str], list[str]] | None:
    """(Home Assistant's ids for the rooms said, their names); None when one isn't a room it knows."""
    import json

    from app.cortex import house_history

    try:
        areas = json.loads(house_history.client(siris).render_template("{% set ns = namespace(a=[]) %}{% for a in areas() %}{% set ns.a = ns.a + [[a, area_name(a)]] %}{% endfor %}{{ ns.a | tojson }}"))
        known = {" ".join(w for w in str(name).lower().split() if w != "room"): (str(i), str(name)) for i, name in areas}
    except Exception:  # noqa: BLE001 - Home Assistant is away, or too old to say
        return None
    rooms = [re.sub(r"^(?:the|my) | room$", "", r.strip().lower()) for r in re.split(r",| and ", said) if r.strip()]
    if not rooms or any(r not in known for r in rooms):
        return None
    return [known[r][0] for r in rooms], [known[r][1].lower() for r in rooms]


def _clean(siris: "SirisAI", text: str) -> "QuickPlan | None":
    from app.cortex.quick import QuickPlan

    m = _CLEAN.match(text)
    robot = _robot(siris) if m else None
    if m is None or robot is None or siris.tools.get("home_assistant_call_service") is None or not int((robot.get("attributes") or {}).get("supported_features") or 0) & CLEAN_AREA:
        return None
    found = _areas(siris, m.group("rooms"))
    if found is None:
        return None
    return QuickPlan("home_assistant_call_service", {"domain": "vacuum", "service": "clean_area", "entity_id": robot["entity_id"], "service_data": {"cleaning_area_id": found[0]}},
                     f"Okay, the vacuum is off to clean the {_join(found[1])}.")


def _no_rooms(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex.quick import QuickPlan

    robot = _robot(siris)
    if robot is None or siris.tools.get("home_assistant_call_service") is None or _areas(siris, m.group("rooms")) is None or int((robot.get("attributes") or {}).get("supported_features") or 0) & CLEAN_AREA:
        return None
    step = QuickPlan("home_assistant_call_service", {"domain": "vacuum", "service": "start", "entity_id": robot["entity_id"]}, "Okay, the vacuum has started.")
    return Instant([], lambda: "I can't send the vacuum to one room: Home Assistant doesn't offer that for it yet.", offer=lambda: ([step], "Shall I start it on the whole place?"))


# ---- cheap power ----

_CHEAP = re.compile(r"^(?:run|start|turn on|put on|do) (?P<what>(?:the |my )?[\w' ]+?) (?:when|once|while) (?:the )?(?:power|electricity|energy|it)(?:'s| is|'ll be| gets) (?:cheap(?:er|est)?|off[- ]peak)$|^(?:run|start|turn on|put on) (?P<what2>(?:the |my )?[\w' ]+?) (?:on|at|during) (?:the )?(?:off[- ]peak|cheap (?:power|rate|electricity))(?: (?:power|rate|time))?$", re.I)
_CHEAP_Q = _rx(r"is (?:it|power|electricity|energy) (?:cheap(?:er)?|off[- ]peak)(?: (?:now|right now|at the moment))?|is it (?:cheaper|better) to (?:run|use|do|put on) (?:the |my )?[\w' ]+? (?:now|tonight|later|overnight)(?: or (?:now|tonight|later|overnight|tomorrow))?|when(?:'s| is) (?:power|electricity|energy|it) (?:cheap(?:est|er)?|off[- ]peak)(?: today| next)?|when should i run (?:the |my )?[\w' ]+?")


def when_cheap(siris: "SirisAI", text: str, commands: Any) -> "QuickPlan | None":
    from app.cortex import later
    from app.cortex.quick import QuickPlan
    from app.energy import service

    m = _CHEAP.match(text)
    if m is None or siris.tools.get("schedule_for_cheap_energy") is None or not service.status(siris)["configured"]:
        return None
    step = commands(f"turn on {m.group('what') or m.group('what2')}")
    if not isinstance(step, QuickPlan) or step.tool != "home_assistant_call_service":
        return None
    what = later.label(siris, step, text)
    return QuickPlan("schedule_for_cheap_energy", {"tool_name": step.tool, "arguments": step.arguments, "reason": what, "deadline_hours": 24},
                     f"Okay, I'll {what} when power is cheap, and within a day at the latest.")


def _cheap(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.cortex import premises

    return premises._cheap(siris, m) if siris.tools.get("energy_status") is not None else None  # noqa: SLF001


# ---- the server ----

_USAGE = _rx(r"(?:which|what) (?:container|app|service|program)s?(?: is| are)? (?:us(?:es|ing|e)|taking(?: up)?|hogging|eating) (?:the most |so much |all the |up all the |up the most )?(?P<w>memory|ram|cpu|processor)(?: on the server)?|(?:is )?(?:anything|something) (?:is )?(?:using|taking|hogging|eating)(?: up)? (?:a lot of|lots of|too much|all the|heaps of|much) (?P<w2>memory|ram|cpu|processor)(?: on the server)?"
             r"|what(?:'s| is) (?:using|taking|hogging|eating)(?: up)? (?:the most |so much |all the |all my )?(?P<w3>memory|ram|cpu|processor)(?: on the server)?")


def _usage(siris: "SirisAI", m: re.Match[str]) -> Instant:
    memory = next(v for k, v in m.groupdict().items() if k.startswith("w") and v).lower() in ("memory", "ram")

    def size(mb: float) -> str:
        return f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{round(mb)} MB"

    def say(rows: Any) -> str:
        if not rows:
            return "No containers are running."
        top = sorted(rows, key=lambda r: -r["memory_mb" if memory else "cpu_percent"])[:3]
        if not memory and top[0]["cpu_percent"] < 20:
            return f"No, it's quiet. The busiest is {top[0]['name']}, at {top[0]['cpu_percent']:g}% of one core."
        said = [f"{r['name']} ({size(r['memory_mb']) if memory else format(r['cpu_percent'], 'g') + '% of a core'})" for r in top]
        return f"{said[0]} is using the most{f', then {_join(said[1:])}' if len(said) > 1 else ''}."

    return Instant([("docker_usage", {})], say)


_PROTOCOLS = _rx(r"(?:what|which) protocols (?:do i have|have i got|are there|can you run|do you (?:have|know))|(?:list|show me|what are) (?:my |the |your )?protocols")


def _protocols(siris: "SirisAI", m: re.Match[str]) -> Instant:
    return Instant([("list_protocols", {})], lambda rows: f"{_some([str(r['name']).replace('_', ' ') for r in rows], 12).capitalize()}. Say \"run {str(rows[0]['name']).replace('_', ' ')}\" to use one." if rows else "There are no protocols yet.")


# ---- the garden ----

_WATER = _rx(r"(?:should|do) i (?:need to )?water (?:the |my )?(?:garden|plants|lawn|grass|yard)(?: (?:today|tonight|tomorrow))?|does the (?:garden|lawn|grass) need water(?:ing)?(?: today)?")


def _water(siris: "SirisAI", m: re.Match[str]) -> Instant:
    def say(days: Any) -> str:
        wet = [(d.get("rain_chance_percent") or 0) for d in days[:2]]
        hot = round(days[0]["high_c"])
        if wet[0] >= 60 or len(wet) > 1 and wet[1] >= 70:
            when = "today" if wet[0] >= 60 else "tomorrow"
            return f"I'd leave it: there's {'an' if str(max(wet))[0] == '8' else 'a'} {wet[0] if when == 'today' else wet[1]}% chance of rain {when}."
        return f"Yes, if it's dry: {hot}° today and not much rain coming ({max(wet)}% at most by tomorrow)." if hot >= 20 else f"Only if the soil's dry: it's a mild {hot}° and there's a {max(wet)}% chance of rain by tomorrow."

    return Instant([("weather_forecast", {"days": 2})], say)


# ---- calls, quiet, and what isn't known ----

_CALL = _rx(r"(?:call|phone|dial|ring|give) (?P<who>(?!me\b|it\b|that\b|this\b|my phone|(?:the )?(?:door)?bell)[\w' ]{2,30}?)(?: a (?:call|ring|buzz))?(?: (?:for me|now|on the phone))?")
_HELP = re.compile(r"\b(?:ambulance|police|fire (?:brigade|department|service|truck)|emergency|triple (?:zero|0|o)|000|911|999|112)\b", re.I)
_HUSH = re.compile(r"^(?:(?:please )?(?:be|stay|keep) quiet|quiet|shut up|shush|shh+|hush|zip it|enough|that's enough|that'll do)(?: please| now| siris)?$", re.I)
_LOST = _rx(r"where(?:'s| is| are|'re| did (?:i|we) (?:put|leave|hide|store|stash)| have (?:i|we) (?:put|left)) (?:the |my |our )(?P<name>[\w'\-]+(?: [\w'\-]+){0,2}?)(?: kept| again| now)?")
_NOT_THINGS = re.compile(r"\b(?:nearest|closest|best|cheapest|next|parcels?|packages?|orders?|deliver(?:y|ies)|flight|plane|train|bus|tram|meeting|appointment|party|event|phone|mobile|iphone|car|dog|cat|wife|husband|partner|"
                         r"mum|dad|mother|father|son|daughter|boss|kids?|children|toilet|bathroom|file|document|email|note|photo|vacuum|robot|sun|moon|money|time|problem|error|setting|settings|button|page|menu)\b", re.I)


_PAPERS = re.compile(r"\b(?:passports?|licen[cs]es?|certificates?|warrant(?:y|ies)|receipts?|insurance|papers|paperwork|contracts?|manuals?|statements?|will|deeds?|registration|bills?)\b", re.I)


def _call_someone(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    from app.core import guest
    from app.household import phones

    who = m.group("who").strip()
    if _HELP.search(m.group(0)):
        return Instant([], lambda: "I can't make phone calls. Call emergency services from your phone now: 000 in Australia.")
    if m.group(0).lower().startswith("give") and not re.search(r"a (?:call|ring|buzz)$", m.group(0), re.I) or len(who.split()) > 2 or re.match(r"^(?:the|a|an|for|off|on|in|back|out|up)\b", re.sub(r"^the (?=[a-z]+$)", "", who, flags=re.I), re.I):
        return None
    try:
        there = not guest.is_on(siris) and siris.tools.get("phone_message") is not None and phones.phone(siris, who) is not None
    except Exception:  # noqa: BLE001 - Home Assistant is away: still no calls
        there = False
    name = who[0].upper() + who[1:]
    return Instant([], lambda: "I can't make phone calls." + (f" I can send a message (\"tell {name} I'm on my way\") or make their phone ring (\"find {name}'s phone\")." if there else ""))


def _lost(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Something it was never told about. Anything it remembers with that word in it is for the model to read."""
    from app.core import guest

    name = m.group("name").lower()
    words = {w.rstrip("s") for w in re.findall(r"[\w']+", name) if w not in ("the", "my", "of", "new", "old", "spare")}
    if siris.tools.get("remember") is None or _NOT_THINGS.search(name) or not words:
        return None
    if any(words & {w.rstrip("s") for w in re.findall(r"[\w']+", str(r.get("content") or "").lower())} for r in siris.memory.list_all()):
        return None
    if any(words <= {w.rstrip("s") for w in re.findall(r"[\w']+", str(s.get("attributes", {}).get("friendly_name") or "").lower())} for s in _states(siris)):
        return None   # a thing in Home Assistant: a tracker, perhaps
    if siris.tools.get("parcel_list") is not None:
        for p in siris.parcels.active():
            if words <= {w.rstrip("s") for w in re.findall(r"[\w']+", str(p.get("label") or "").lower())}:
                return Instant([("parcel_list", {})], lambda _rows: f"In the post: {p['label']} ({p.get('status_text') or p.get('status') or 'no news yet'}).")
    if siris.tools.get("documents_search") is not None and _PAPERS.search(name):
        return None   # it may be among your documents
    are = "are" if name.endswith("s") and not name.endswith("ss") else "is"
    if guest.is_on(siris):
        return None
    return Instant([], lambda: f"I don't know where your {name} {are}. Tell me once, like \"the {name} {are} in the top drawer\", and I'll remember.")


def _said(text: str) -> Any:
    return lambda siris, m: Instant([], lambda: text)


def command(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """`text` in plain order (app/cortex/spoken.py)."""
    for shape, build in ((_SEEK, _seek), (_LOUD, _loud), (_LEVEL, _level)):
        if m := shape.match(text):
            return build(siris, m)
    return _clean(siris, text)


def _snooze_shape() -> re.Pattern[str]:
    from app.cortex.dated import _SNOOZE

    return _SNOOZE


SHAPES = [("no timer", _NO_TIMER, _no_timer), ("no snooze", _snooze_shape(), _no_snooze), ("no seek", _SEEK, _no_seek), ("nothing playing", _IN_ROOM, _nothing_playing), ("ends", _ENDS, _ends),
          ("subtitles", _SUBTITLES, _said("I can't switch subtitles on or off: TVs don't offer that to Home Assistant. The TV's remote can.")),
          ("none lit", _LEVEL, _none_lit), ("one room", _CLEAN, _no_rooms), ("no heat", _warmer_shape(), _no_heat), ("cheap", _CHEAP_Q, _cheap), ("cheap", _CHEAP, lambda s, m: None if s.tools.get("energy_status") is None else _cheap_off(s)),
          ("usage", _USAGE, _usage), ("protocols", _PROTOCOLS, _protocols), ("water", _WATER, _water), ("call", _CALL, _call_someone), ("hush", _HUSH, _said("Okay.")), ("lost", _LOST, _lost)]


def _cheap_off(siris: "SirisAI") -> Instant | None:
    from app.energy import service

    return None if service.status(siris)["configured"] else _cheap(siris, re.match("", ""))   # type: ignore[arg-type]


__all__ = ["SHAPES", "command", "level", "timers", "when_cheap"]
