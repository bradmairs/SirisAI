"""Two things at once, and things for later, without the model (4.85.0).

"Turn off the lounge lights and the TV", "turn the heater off in 30 minutes", "all the lights off at 11", "turn the fan
on for 20 minutes": app/cortex/quick.py used to hand these to the model because of the "and", "in" or "at". Here the
time is taken off the sentence and the rest is split at the "and"; each part has to be a quick command by itself. When
any part isn't, the whole message goes to the model as before: nothing is ever half understood.

A time without am or pm is the next one coming, and the answer always says which. A time after two separate commands
("turn the fan on and turn the lamp off at 11") could belong to either, so that's the model's too.

Things for later are kept here and run by the scheduler (`run`, every 15 seconds), so they survive a restart. Only what
needs no OK can wait: a lock, the garage or a server asks when it happens, so it can't be left for later. One that's more
than ten minutes late, because SirisAI was off, isn't run; a card says so instead.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock, passing, plain_errors

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

logger = logging.getLogger(__name__)

KEY = "later:actions"
MOST = 30
FURTHEST = timedelta(days=7)
TOO_LATE = timedelta(minutes=10)
KEEP_TRYING = timedelta(minutes=10)   # 4.107.0: while Home Assistant is restarting or out of reach
OFF_LATE = timedelta(hours=2)   # turning something off is worth doing late: the heater that was to go off at 11
SAY_LATE = timedelta(minutes=3)
PARTS = 6
SWITCHING = {"home_assistant_call_service", "home_assistant_media_control", "run_scene", "music_play", "music_move", "music_pause_all", "announce"}
_lock = threading.RLock()

_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "forty five": 45, "sixty": 60, "ninety": 90}
_AMOUNT = rf"(?:\d{{1,3}}|{'|'.join(sorted(_NUMBERS, key=len, reverse=True))})"
_LENGTH = rf"(?P<half>half an hour)|(?P<n>{_AMOUNT}) (?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?)(?P<more> and a half)?"
_DAY = r"(?P<day{0}>tonight|today|tomorrow(?: morning| afternoon| evening| night)?|this (?:morning|afternoon|evening))"
_CLOCK = r"(?:at |@ ?)(?:(?P<h>\d{1,2})(?:[:.](?P<m>[0-5]\d))? ?(?P<ap>a\.?m\.?|p\.?m\.?)?(?: ?o'?clock)?|(?P<named>midnight|midday|noon))"
_WHENS = [(kind, re.compile(body, re.I)) for kind, body in (
    ("in", rf"^(?P<rest>.+?),? in (?:{_LENGTH})$"), ("in", rf"^in (?:{_LENGTH}),? (?P<rest>.+)$"),
    ("for", rf"^(?P<rest>.+?),? for (?:{_LENGTH})$"),
    ("at", rf"^(?P<rest>.+?),?(?: {_DAY.format(1)})? {_CLOCK}(?: {_DAY.format(2)})?$"),
    ("at", rf"^(?:{_DAY.format(1)} )?{_CLOCK}(?: {_DAY.format(2)})?,? (?P<rest>.+)$"),
)]
_TIDY = re.compile(r"^(?:please|hey siris|siris|ok siris|can you|could you)[, ]+|[, ]+please$|[.!?]+$", re.I)
_VERB = re.compile(r"^((?:turn|switch|put) (?:on|off))\b", re.I)
_BARE_VERB = re.compile(r"^(turn|switch|put)\b", re.I)
_STATE_LAST = re.compile(r"^(?:turn|switch|put)\b.+ (on|off)$", re.I)
_ANY_VERB = re.compile(r"^(?:turn|switch|put|dim|set|bring|play|pause|stop|resume|mute|unmute|run|activate|start|skip|next|previous)\b", re.I)
_CONDITION = re.compile(r"\b(?:every|each|daily|unless|until|when|whenever|if|before|after|weekdays?|weekends?|remind|everyone|except|but)\b", re.I)
_LIGHTS_OFF = re.compile(r"^(?:all (?:of )?(?:the )?)?lights (?:off|out)$", re.I)


@dataclass
class Several:
    """Quick commands to run one after another."""

    steps: list["QuickPlan"]
    reply: str = ""   # said when they all worked, instead of one after another


@dataclass
class When:
    kind: str        # "in", "at" or "for"
    at: datetime     # UTC
    rest: str        # the sentence without it


def _length(m: re.Match[str]) -> timedelta | None:
    if m.group("half"):
        return timedelta(minutes=30)
    said = m.group("n").lower()
    n = int(said) if said.isdigit() else _NUMBERS[said]
    unit = m.group("unit").lower()
    size = timedelta(seconds=1) if unit.startswith("s") else timedelta(minutes=1) if unit.startswith("m") else timedelta(hours=1)
    return n * size + (size / 2 if m.group("more") else timedelta()) or None


def _clock(m: re.Match[str], now: datetime, zone: Any) -> datetime | None:
    """The moment meant, or None when it could be two."""
    local = now.astimezone(zone)
    day = (m.group("day1") or m.group("day2") or "").lower()
    named, half = (m.group("named") or "").lower(), (m.group("ap") or "").lower().replace(".", "")
    minute = int(m.group("m") or 0)
    hours: list[int]
    if named:
        hours = [0 if named == "midnight" else 12]
    else:
        h = int(m.group("h"))
        if h > 23 or (half and not 1 <= h <= 12):
            return None
        if half:
            hours = [h % 12 + (12 if half == "pm" else 0)]
        elif h > 12 or h == 0:
            hours = [h]
        elif "morning" in day:
            hours = [h % 12]
        elif day in ("tonight", "this evening", "tomorrow evening", "tomorrow night"):
            hours = [h % 12 + 12] if 5 <= h < 12 else [h % 12]   # "tonight at 1" is after midnight
        elif "afternoon" in day:
            hours = [h % 12 + 12]
        elif day.startswith("tomorrow"):
            return None   # "tomorrow at 7": morning or evening?
        else:
            hours = [h % 12, h % 12 + 12]
    start = local.date() + timedelta(days=1 if day.startswith("tomorrow") else 0)
    after_midnight = day in ("tonight", "this evening", "tomorrow night") and hours[0] < 5
    found = []
    for extra in ((1,) if after_midnight else (0,) if day else (0, 1)):
        for hour in hours:
            d = start + timedelta(days=extra)
            at = datetime(d.year, d.month, d.day, hour, minute, tzinfo=zone).astimezone(UTC)
            if at > now:
                found.append(at)
    return min(found, default=None)


def split_time(text: str, now: datetime, zone: Any) -> When | None:
    for kind, shape in _WHENS:
        m = shape.match(text)
        if m is None:
            continue
        if kind == "at":
            at = _clock(m, now, zone)
        else:
            length = _length(m)
            at = now + length if length else None
        if at is not None and at - now <= FURTHEST:
            return When(kind, at, m.group("rest").strip(" ,"))
        return None
    return None


def parts(text: str) -> list[str] | None:
    """The commands in one sentence, each whole: "turn off the lamp and the TV" -> "turn off the lamp", "turn off the TV".
    None when it can't be split fairly."""
    pieces = [p.strip(" ,") for p in re.split(r",? and (?:then )?|, ", text) if p.strip(" ,")]
    if not 2 <= len(pieces) <= PARTS:
        return None
    first, last = _VERB.match(pieces[0]), _STATE_LAST.match(pieces[-1])
    bare = _BARE_VERB.match(pieces[0])
    state = re.search(r" (on|off)$", pieces[-1], re.I)
    out: list[str] = []
    verb = first.group(1) if first else None
    if not first and bare and state and not last and not any(_ANY_VERB.match(p) for p in pieces[1:]):
        # "turn the lamp and the fan off": the word at the end is for all of them
        return [f"{bare.group(1)} {state.group(1)} {re.sub(rf'^{bare.group(1)} ', '', re.sub(r' (?:on|off)$', '', p, flags=re.I), flags=re.I)}" for p in pieces]
    for p in pieces:
        if _VERB.match(p):
            verb = _VERB.match(p).group(1)  # type: ignore[union-attr]
        elif _ANY_VERB.match(p):
            verb = None
        elif verb:
            p = f"{verb} {p}"
        else:
            return None
        out.append(p)
    return out


def _own_verbs(text: str) -> bool:
    return sum(bool(_ANY_VERB.match(p.strip())) for p in re.split(r",? and (?:then )?|, ", text)) > 1


def said_when(at: datetime, now: datetime, zone: Any) -> str:
    """"at 11:00 pm", "tomorrow at 7:00 am", "on Friday at 6:30 pm"."""
    there, here = at.astimezone(zone), now.astimezone(zone)
    clock_ = f"at {there:%-I:%M %p}".replace("AM", "am").replace("PM", "pm")
    days = (there.date() - here.date()).days
    return clock_ if days == 0 else f"tomorrow {clock_}" if days == 1 else f"on {there:%A} {clock_}"


def label(siris: "SirisAI", step: "QuickPlan", said: str) -> str:
    """What it does, to say back: "turn the Heater off"."""
    a = step.arguments
    names = re.match(r"^Done, (?:the )?(.+?) (?:is|are) ", step.reply or "")
    service = str(a.get("service") or (f"turn_{a['action']}" if a.get("action") in ("on", "off") else ""))
    if a.get("entity_id") == "all":
        return "turn all the lights off"
    if step.tool == "music_play":   # 4.98.0
        return f"play {a['query']}" + (f" in the {a['room']}" if a.get("room") else "")
    if step.tool == "music_pause_all":
        return "pause everything that's playing"
    if step.tool == "music_move":
        return f"move the music to the {a['to_room']}"
    if step.tool == "announce":
        return f"say \"{str(a['message']).rstrip('.')}\" " + (f"in the {a['room']}" if a.get("room") else "everywhere")
    if names and service in ("turn_on", "turn_off"):
        pct = (a.get("service_data") or {}).get("brightness_pct")
        return f"set the {names.group(1)} to {pct}%" if pct else f"turn the {names.group(1)} {service.removeprefix('turn_')}"
    if names and service == "set_temperature":
        return f"set the {names.group(1)} to {(a.get('service_data') or {}).get('temperature'):g}°"
    return f"do \"{said}\""


def _wait(siris: "SirisAI", step: "QuickPlan", at: datetime, said: str, now: datetime, lead: str = "Okay, I'll") -> "QuickPlan":
    from app.cortex.quick import QuickPlan

    what = label(siris, step, said)
    zone = clock.get_zone(siris.settings.timezone)
    return QuickPlan("do_later", {"tool_name": step.tool, "arguments": step.arguments, "at": at.isoformat(), "what": what}, f"{lead} {what} {said_when(at, now, zone)}.")


def _back(step: "QuickPlan", siris: "SirisAI | None" = None) -> "QuickPlan | None":
    """The opposite, for "for 20 minutes"."""
    from app.cortex.quick import QuickPlan

    if step.tool == "home_assistant_media_control" and step.arguments.get("action") in ("on", "off"):
        was = step.arguments["action"]
        other = "off" if was == "on" else "on"
        return QuickPlan(step.tool, {**step.arguments, "action": other}, re.sub(rf" {was}\.$", f" {other}.", step.reply or ""))
    service = step.arguments.get("service")
    if siris is not None and service == "set_temperature" and isinstance(step.arguments.get("entity_id"), str):   # 4.105.0: back to what it's set to now
        from app.cortex import clarify

        now = next((s for s in clarify.states(siris) if s["entity_id"] == step.arguments["entity_id"]), None)
        was = ((now or {}).get("attributes") or {}).get("temperature")
        if now is None or not isinstance(was, (int, float)):
            return None
        return QuickPlan(step.tool, {**step.arguments, "service_data": {"temperature": was}}, f"Done, the {clarify.label(now)} is set to {was:g}°.")
    if step.tool != "home_assistant_call_service" or service not in ("turn_on", "turn_off") or step.arguments.get("entity_id") == "all":
        return None
    other = "turn_off" if service == "turn_on" else "turn_on"
    word, was = other.removeprefix("turn_"), str(service).removeprefix("turn_")
    reply = re.sub(r"(?: at \d+%| " + was + r")\.$", f" {word}.", step.reply or "")
    return QuickPlan(step.tool, {k: v for k, v in {**step.arguments, "service": other}.items() if k != "service_data"}, reply)


def _ends(text: str, now: datetime, zone: Any) -> tuple[str, datetime | None, datetime] | None:
    """(the command, when it starts or None for now, when it stops): "... until 10", "... at 6 am tomorrow for an hour" (4.109.0)."""
    if m := re.match(r"^(?P<rest>.+?),? (?:until|till) (?P<at>[\w:. ']+)$", text, re.I):
        stop = split_time(f"{m.group('rest')} at {m.group('at')}", now, zone)
        if stop is None or stop.kind != "at" or _CONDITION.search(stop.rest):
            return None
        start = split_time(stop.rest, now, zone)
        if start is not None and (start.kind == "for" or start.at >= stop.at):
            return None
        return (start.rest, start.at, stop.at) if start else (stop.rest, None, stop.at)
    long = split_time(text, now, zone)
    if long is None or long.kind != "for" or _CONDITION.search(long.rest):
        return None
    start = split_time(long.rest, now, zone)
    return (start.rest, start.at, start.at + (long.at - now)) if start is not None and start.kind != "for" else None


def _from_to(siris: "SirisAI", rest: str, start: datetime | None, stop: datetime, single: Any, now: datetime) -> "Several | None":
    step = single(rest)
    back = _back(step, siris) if getattr(step, "tool", None) in SWITCHING else None
    if back is None or siris.tools.get("do_later") is None:
        return None
    return Several([step if start is None else _wait(siris, step, start, rest, now), _wait(siris, back, stop, rest, now, "I'll")])


def plan(siris: "SirisAI", text: str, single: Any, now: datetime | None = None) -> "Several | QuickPlan | Question | None":
    """`single(text)` plans one plain command (app/cortex/quick.py)."""
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan

    now = now or datetime.now(UTC)
    before = None
    while before != text:
        before, text = text, _TIDY.sub("", text).strip()
    if m := re.match(r"^(?:leave|keep) (?P<what>(?:the |my )?(?!it\b|that\b)[\w' \-]+?) (?P<way>on|running) (?P<long>(?:for|until|till) .+)$", text, re.I):   # 4.106.0
        text = f"turn on {m.group('what')} {m.group('long')}"
    text = re.sub(r"^only (?=turn|switch|put|leave|keep|run)", "", re.sub(r"\bonly (?=(?:for|until|till)\b)", "", text, flags=re.I), flags=re.I)
    if m := re.match(r"^(?:run|leave on|keep on) (?P<what>(?:the |my )?(?!it\b|that\b)[\w' \-]+?) (?P<long>(?:for|until|till) .+)$", text, re.I):   # 4.109.0
        text = f"turn on {m.group('what')} {m.group('long')}"
    if (ends := _ends(text, now, clock.get_zone(siris.settings.timezone))) is not None:
        return _from_to(siris, *ends, single, now)
    if _CONDITION.search(re.sub(r"\bin the (?:morning|evening)\b|\b(?:tell|let|to) everyone\b", "", text, flags=re.I)):
        return None
    when = split_time(text, now, clock.get_zone(siris.settings.timezone))
    if when is not None and siris.tools.get("do_later") is None:
        return None
    rest = when.rest if when else text
    if _LIGHTS_OFF.match(rest):
        rest = "turn off all the lights"
    whole = single(rest) if when else None   # a device can have "and" in its name
    said = [rest]
    if isinstance(whole, Question):
        if when is None or when.kind == "for":
            return None
        return Question([Option(o.label, *_as_option(_wait(siris, QuickPlan(o.tool, o.arguments, o.reply), when.at, rest, now))) for o in whole.options],
                        text=whole.text)
    if whole is not None:
        steps = [whole]
    else:
        split = parts(rest)
        if split is None or (when is not None and _own_verbs(rest)):
            return None
        said, steps = split, []
        for p in split:
            step = single(p)
            if step is None or isinstance(step, Question):
                return None
            if step not in steps:   # "the salt and pepper lamp" is one thing
                steps.append(step)
        said = said if len(steps) == len(said) else [rest] * len(steps)
    if any(s.tool not in SWITCHING for s in steps):
        return None
    if when is None:
        return Several(steps) if len(steps) > 1 else steps[0]
    if when.kind == "for":
        backs = [_back(s, siris) for s in steps]
        if any(b is None for b in backs):
            return None
        return Several([*steps, *(_wait(siris, b, when.at, w, now, "I'll") for b, w in zip(backs, said, strict=True))])  # type: ignore[arg-type]
    waits = [_wait(siris, s, when.at, w, now) for s, w in zip(steps, said, strict=True)]
    return waits[0] if len(waits) == 1 else Several(waits)


def _as_option(p: "QuickPlan") -> tuple[str, dict[str, Any], str | None]:
    return p.tool, p.arguments, p.reply


def together(replies: list[str]) -> str:
    """"Done, the A is off." and "Done, the B is off." as one sentence."""
    done = [r.removeprefix("Done, ").rstrip(".") for r in replies if r.startswith("Done, ")]
    waits = [re.sub(r"^(?:Okay, )?I'll ", "", r).rstrip(".") for r in replies if re.match(r"(?:Okay, )?I'll ", r)]
    rest = [r for r in replies if not r.startswith("Done, ") and not re.match(r"(?:Okay, )?I'll ", r)]

    def joined(items: list[str]) -> str:
        return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"

    if len(waits) > 1:   # the same time said once
        tails = {m.group(0) for w in waits if (m := re.search(r" (?:tomorrow |on \w+ )?at [\d:]+ [ap]m$", w))}
        if len(tails) == 1:
            tail = tails.pop()
            waits = [w.removesuffix(tail) for w in waits]
            waits[-1] += tail
    out = []
    if done:
        out.append(f"Done, {joined(done)}.")
    if waits:
        out.append(f"{'' if done else 'Okay, '}I'll {joined(waits)}.")
    return " ".join([*out, *rest])


# ---- kept until it's time ----

def waiting(siris: "SirisAI") -> list[dict[str, Any]]:
    return sorted(siris.state.get(KEY) or [], key=lambda e: e["at"])


def _checked(siris: "SirisAI", tool_name: str, arguments: dict[str, Any]) -> None:
    from app.plugins.base import ToolPermission

    tool = siris.tools.get(tool_name)
    if tool is None:
        raise ValueError(f"There's no tool called '{tool_name}'.")
    if tool_name in siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools() or tool.permission is ToolPermission.RESTRICTED:  # noqa: SLF001
        raise ValueError("That can't be done here.")
    if tool.permission is ToolPermission.READ:
        raise ValueError(f"{tool_name} only looks things up, so there's nothing to do later. For a reminder use set_reminder.")
    if tool_name in ("do_later", "cancel_planned_action", "undo_last", "run_protocol", "undo_last_protocol"):
        raise ValueError(f"{tool_name.replace('_', ' ')} can't be left for later.")
    if tool.permission is ToolPermission.CONFIRM_REQUIRED and tool.needs_confirmation(arguments):
        raise ValueError("That one needs your OK at the time, so it can't be left for later. I can remind you instead.")


def add(siris: "SirisAI", tool_name: str, arguments: dict[str, Any], at: datetime, what: str = "", now: datetime | None = None) -> dict[str, Any]:
    from app.core.user_context import get_current_user_id

    now = now or datetime.now(UTC)
    _checked(siris, tool_name, arguments)
    if at <= now - timedelta(minutes=1):
        raise ValueError("That time has already passed.")
    if at - now > FURTHEST:
        raise ValueError("That's more than a week away: make it a reminder or a calendar event.")
    with _lock:
        items = waiting(siris)
        if len(items) >= MOST:
            raise ValueError(f"There are already {MOST} things waiting; cancel one first.")
        entry = {"id": (siris.state.get(f"{KEY}:last") or 0) + 1, "at": at.astimezone(UTC).isoformat(), "tool": tool_name, "arguments": arguments,
                 "what": (what or tool_name.replace("_", " "))[:200], "user": get_current_user_id(), "created": now.isoformat()}
        siris.state.set(f"{KEY}:last", entry["id"])
        siris.state.set(KEY, [*items, entry])
    zone = clock.get_zone(siris.settings.timezone)
    return {"id": entry["id"], "what": entry["what"], "at": at.astimezone(zone).isoformat(), "message": f"Okay, I'll {entry['what']} {said_when(at, now, zone)}."}


def _meant(entry: dict[str, Any], which: int | str) -> bool:
    if isinstance(which, int) or str(which).isdigit():
        return entry["id"] == int(which)
    words = set(re.findall(r"\w+", str(which).lower())) - {"the", "my", "timer", "turn", "off", "on", "set", "when", "to"}
    return bool(words) and words <= set(re.findall(r"\w+", entry["what"].lower()))


def cancel(siris: "SirisAI", which: int | str) -> list[dict[str, Any]]:
    """By number, or by words in what it does ("heater"); what's waiting for something to happen too (4.94.0)."""
    from app.cortex import ask_again, away, whenever

    with _lock:
        items = waiting(siris)
        gone = [e for e in items if _meant(e, which)]
        if gone:
            siris.state.set(KEY, [e for e in items if e not in gone])
    return gone + whenever.cancel(siris, which) + away.cancel(siris, lambda e: _meant(e, which)) + ask_again.cancel(siris, lambda e: _meant(e, which))


def _at_clock(at: datetime) -> str:
    return f"{at:%-I:%M %p}".replace("AM", "am").replace("PM", "pm")


def try_again(siris: "SirisAI", entry: dict[str, Any], now: datetime, why: str) -> None:
    """Back on the list, so it can still be seen and cancelled: tried again in half a minute, then every minute or so."""
    tries = int(entry.get("tries") or 0) + 1
    with _lock:
        siris.state.set(KEY, [*waiting(siris), {**entry, "tries": tries, "why": why, "next": (now + timedelta(seconds=30 if tries < 4 else 60)).isoformat()}])


def run(siris: "SirisAI", now: datetime | None = None) -> list[dict[str, Any]]:
    """Do what's due. Each is taken off the list first, so nothing runs twice."""
    now = now or datetime.now(UTC)
    with _lock:
        items = waiting(siris)
        due = [e for e in items if datetime.fromisoformat(e.get("next") or e["at"]) <= now]
        if not due:
            return []
        siris.state.set(KEY, [e for e in items if e not in due])
    out = []
    for e in due:
        why = None
        late, off = now - datetime.fromisoformat(e["at"]), passing.turns_off(e["tool"], e["arguments"])
        if late > (OFF_LATE if off else TOO_LATE):
            why = e.get("why") or "SirisAI wasn't running at the time, so it was left."
        else:
            try:
                _checked(siris, e["tool"], e["arguments"])
                siris.run_tool(e["tool"], e["arguments"], trigger=f"later: you asked me to {e['what']}")
            except Exception as exc:  # noqa: BLE001
                said_why = plain_errors.say(exc, e["tool"])[:300] or type(exc).__name__
                if late < (OFF_LATE if off else KEEP_TRYING) and passing.passes(siris, exc, e["tool"], e["arguments"]):
                    logger.info("Something left for later will be tried again: %s", said_why)
                    try_again(siris, e, now, said_why)
                    continue
                logger.warning("Something left for later failed", exc_info=True)
                why = said_why
        if why is None and late > SAY_LATE:
            zone = clock.get_zone(siris.settings.timezone)
            because = f" {e['why']}" if e.get("why") else " SirisAI wasn't running at the time."
            siris.attention.raise_item(f"later:{e['id']}", "info", f"Done late: {e['what']}"[:200], source="later", severity="info",
                                       body=f"It was for {_at_clock(datetime.fromisoformat(e['at']).astimezone(zone))} and was done at {_at_clock(now.astimezone(zone))}.{because}")
        if why:
            said = f"I didn't {e['what']}"
            siris.attention.raise_item(f"later:{e['id']}", "alert", said[:200], source="later", severity="attention", body=why)
            if siris.tools.get("notify") is not None:
                try:
                    siris.run_tool("notify", {"title": "SirisAI", "message": f"{said}. {why}"}, trigger="later: it couldn't be done")
                except Exception:  # noqa: BLE001 - it's in the feed either way
                    logger.info("Couldn't push that something left for later failed", exc_info=True)
        out.append({"id": e["id"], "what": e["what"], "ok": why is None})
    return out


__all__ = ["Several", "add", "cancel", "plan", "run", "together", "waiting"]
