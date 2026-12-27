"""What happens at set times, by voice (NEXT_VERSION).

"Turn off the lounge lights every night at 11" already made a Home Assistant automation (app/cortex/whenever.py). This adds
the other ways of saying it ("on weekdays at 6am", "half an hour before sunset every day"), and looking after one once it's
there: pause it, start it again, skip one day, or move it to another time. Only the automations SirisAI made are touched.

A skipped day is kept here, not left to a timer: the automation goes off when the day starts and comes back on when it ends,
and coming back on is tried until Home Assistant says it's done, however long SirisAI or Home Assistant was away.

"Tell me the weather every weekday at 7" is a repeating reminder that holds the question. It's answered when it's due.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.clarify import Question
    from app.cortex.quick import QuickPlan

logger = logging.getLogger(__name__)

SKIPS = "plans:skips"   # [{"id": the automation's, "from": UTC, "until": UTC, "day": local date, "off": turned off yet}]
_lock = threading.RLock()
_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY = rf"(?:{'|'.join(_NAMES)})"

# ---- setting one up: the other ways of saying it ----

_LIST = rf"{_DAY}s?(?:(?:,? and |, ?| & ){_DAY}s?)*"
_CLOCK = r"\d{1,2}(?:[:.][0-5]\d)? ?(?:am|pm|a\.m\.|p\.m\.)?(?: ?o'?clock)?"
_PIECES = [(kind, body) for kind, body in (
    ("days", rf"(?:on |for )?(?:every|each) (?:{_LIST}|weekdays?|weekends?|work ?days?|days?|mornings?|nights?|evenings?|afternoons?)"),
    ("days", rf"(?:on )?(?:the )?(?:weekdays|weekends|work ?days)|on (?:{_DAY}s)(?:(?:,? and |, ?| & ){_DAY}s)*|daily|nightly"),
    ("days", r"always"),
    ("sun", r"(?P<n>half an hour|an hour|\d{1,3} (?:minutes?|mins?|hours?)) (?P<side>before|after) (?:the )?(?P<sun>sunset|sunrise|sundown|sunup|dark|dawn|dusk)"),
    ("sun", r"at (?P<sun>sunset|sunrise|sundown|sunup|dusk|dawn)"),
    ("at", rf"at (?:{_CLOCK}|midnight|noon|midday)|\d{{1,2}}(?:[:.][0-5]\d)? ?(?:am|pm|a\.m\.|p\.m\.)"),
    ("part", r"in the (?:morning|afternoon|evening)|at night"),
)]
_FRONT = [(k, re.compile(rf"^(?:{b})(?=$|[, ])[, ]*", re.I)) for k, b in _PIECES]
_BACK = [(k, re.compile(rf"(?:^|[, ]+)(?:{b})$", re.I)) for k, b in _PIECES]


def _take(text: str) -> tuple[str, dict[str, re.Match[str]]] | None:
    """The day and time words off both ends. None when a kind is said twice."""
    rest, got, going = text.strip(), {}, True   # type: ignore[var-annotated]
    while going and rest:
        going = False
        for shape_kind, shape in (*_FRONT, *_BACK):
            m = shape.search(rest)
            if m is None:
                continue
            if shape_kind in got:
                if "always" not in (m.group(0).strip(" ,").lower(), got[shape_kind].group(0).strip(" ,").lower()):
                    return None
                if got[shape_kind].group(0).strip(" ,").lower() == "always":
                    got[shape_kind] = m
            else:
                got[shape_kind] = m
            rest = (rest[:m.start()] + rest[m.end():]).strip(" ,")
            going = True
            break
    return rest, got


def _time(said: str, part: str = "") -> tuple[int, int] | None:
    """(hour, minute); None when it could be morning or evening."""
    at = re.sub(r"^at ", "", re.sub(r"\.(?=m)|(?<=m)\.| ?o'?clock", "", said.lower().strip(" ,"))).replace(".", ":").strip()
    if at in ("midnight", "noon", "midday"):
        return (0 if at == "midnight" else 12), 0
    m = re.fullmatch(r"(\d{1,2})(?::(\d\d))? ?(am|pm)?", at)
    if m is None:
        return None
    hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
    if hour > 23 or half and not 1 <= hour <= 12:
        return None
    if half:
        return hour % 12 + (12 if half == "pm" else 0), minute
    if hour == 0 or hour > 12:
        return hour, minute
    if "morning" in part:
        return hour % 12, minute
    if re.search("afternoon|evening", part) or re.search("night", part) and hour >= 4 and hour != 12:
        return hour % 12 + 12, minute
    return (hour % 12, minute) if "night" in part else None


def spoken_time(hour: int, minute: int) -> str:
    return f"{hour % 12 or 12}:{minute:02d} {'am' if hour < 12 else 'pm'}"


def _days(said: str) -> tuple[list[str], str]:
    """(Home Assistant's days, how to say it). No days means every day."""
    said = said.lower().strip(" ,")
    if re.search(r"week ?day|work ?day", said):
        return ["mon", "tue", "wed", "thu", "fri"], "every weekday"
    if "weekend" in said:
        return ["sat", "sun"], "every weekend"
    named = sorted({_NAMES.index(d) for d in re.findall(_DAY, said)})
    if not named:
        return [], "every day"
    names = [_NAMES[d].title() for d in named]
    return [_NAMES[d][:3] for d in named], "every " + (names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}")


def daily(siris: "SirisAI", text: str, doing: Any) -> "QuickPlan | None":
    """"Turn the heater on at 6am on weekdays", "close the blinds half an hour before sunset every day"."""
    from app.cortex import whenever

    taken = _take(text)
    if taken is None or not taken[0] or "days" not in taken[1] or ("at" in taken[1]) == ("sun" in taken[1]):
        return None
    do, got = taken
    days, named = _days(got["days"].group(0))
    condition = [{"condition": "time", "weekday": days}] if days else []
    if "sun" in got:
        m = got["sun"]
        event = "sunrise" if m.group("sun").lower() in ("sunrise", "sunup", "dawn") else "sunset"
        trigger, when = {"platform": "sun", "event": event}, f"{named} at {event}"
        if m.groupdict().get("side"):
            length = m.group("n").lower()
            minutes = 30 if length.startswith("half") else 60 if length.startswith("an ") else int(length.split()[0]) * (60 if "hour" in length else 1)
            if not 0 < minutes <= 360:
                return None
            trigger["offset"] = f"{'-' if m.group('side').lower() == 'before' else '+'}{minutes // 60:02d}:{minutes % 60:02d}:00"
            when = f"{named} {length} {m.group('side').lower()} {event}"
        return whenever._automation(siris, trigger, condition, when, do, doing)  # noqa: SLF001
    at = _time(got["at"].group(0), got["part"].group(0) if "part" in got else got["days"].group(0))
    if at is None:
        return None
    return whenever._automation(siris, {"platform": "time", "at": f"{at[0]:02d}:{at[1]:02d}:00"}, condition, f"{named} at {spoken_time(*at)}", do, doing)  # noqa: SLF001


# ---- one that's there: its times, from its name ----

_ENDS = re.compile(rf" (?P<days>every (?:day|weekday|weekend|{_DAY}(?:(?:, | and ){_DAY})*)) at (?P<at>\d{{1,2}}:\d\d [ap]m)$", re.I)


def _own(siris: "SirisAI", automation_id: str) -> dict[str, Any]:
    from app.cortex import plans

    row = next((e for e in plans.every(siris) if e["id"] == str(automation_id)), None)
    if row is None:
        raise ValueError("That isn't one of the schedules I set up, or Home Assistant isn't answering.")
    return row


def _short(what: str) -> str:
    from app.cortex import plans

    return plans._small(re.sub(r" every (?:day|week|\w+day).*$", "", what, flags=re.I))  # noqa: SLF001


# ---- a day off ----

def skipping(siris: "SirisAI") -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in siris.state.get(SKIPS) or []}


def forget_skip(siris: "SirisAI", automation_id: str) -> None:
    """It was paused, started or removed by hand: that's what stands."""
    with _lock:
        rows = siris.state.get(SKIPS) or []
        if any(e["id"] == automation_id for e in rows):
            siris.state.set(SKIPS, [e for e in rows if e["id"] != automation_id])


def _switch(siris: "SirisAI", entity: str, on: bool, trigger: str) -> None:
    siris.run_tool("home_assistant_call_service", {"domain": "automation", "service": "turn_on" if on else "turn_off", "entity_id": entity}, confirmed=True, trigger=trigger)


def skip(siris: "SirisAI", automation_id: str, day: date | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Leave out one day (local), today by default."""
    row, zone = _own(siris, automation_id), clock.get_zone(siris.settings.timezone)
    local = (now or datetime.now(UTC)).astimezone(zone)
    day, ends = day or local.date(), _ENDS.search(row["what"])
    if not row["on"] and row["id"] not in skipping(siris):
        return {"message": "It's paused already, so it won't run then."}
    if not 0 <= (day - local.date()).days <= 31:
        raise ValueError("I can skip a day in the next month.")
    if ends and (days := _days(ends.group("days"))[0]) and _NAMES[day.weekday()][:3] not in days:
        return {"message": f"It doesn't run on {day:%A}: it's {_days(ends.group('days'))[1]}."}
    midnight = datetime(day.year, day.month, day.day, tzinfo=zone)
    start, end = midnight, midnight + timedelta(days=1)
    if ends:
        hour, minute = _time(ends.group("at")) or (12, 0)
        at = midnight.replace(hour=hour, minute=minute)
        if at <= local:
            return {"message": f"It's already run {'today' if day == local.date() else 'then'}: it's at {spoken_time(hour, minute)}."}
        if hour < 2 or hour > 21:   # close to midnight: keep the switching well away from it
            start, end = at - timedelta(hours=6), at + timedelta(hours=6)
    entry = {"id": row["id"], "from": start.astimezone(UTC).isoformat(), "until": end.astimezone(UTC).isoformat(), "day": day.isoformat(), "off": False}
    with _lock:
        before = skipping(siris).get(row["id"])
        if before and before["off"]:
            entry["off"] = True   # off already, for a day before this one: it comes back on after the later of the two
            entry["from"], entry["until"] = min(before["from"], entry["from"]), max(before["until"], entry["until"])
        siris.state.set(SKIPS, [e for e in siris.state.get(SKIPS) or [] if e["id"] != row["id"]] + [entry])
    check(siris, now)
    said = _said_day(day, local.date())
    return {"skipped": row["id"], "day": day.isoformat(), "what": row["what"], "message": f"Okay, I'll skip it {said}: {_short(row['what'])}. It carries on after that."}


def _said_day(day: date, today: date) -> str:
    gap = (day - today).days
    return "today" if gap == 0 else "tomorrow" if gap == 1 else f"on {day:%A}" if gap < 7 else f"on {day:%A} {day.day} {day:%B}"


def check(siris: "SirisAI", now: datetime | None = None) -> int:
    """Every half minute while something's skipped. How many were switched. What fails stays, and is tried next time."""
    client = getattr(siris.tools.get("home_assistant_create_automation"), "_client", None)
    if client is None:
        return 0
    now, done = now or datetime.now(UTC), 0
    with _lock:
        rows = siris.state.get(SKIPS) or []
        due = [e for e in rows if datetime.fromisoformat(e["until"]) <= now or not e["off"] and datetime.fromisoformat(e["from"]) <= now]
        if not due:
            return 0
        there = {str((s.get("attributes") or {}).get("id")): s for s in client.list_states() if str(s.get("entity_id", "")).startswith("automation.")}
        if not there:
            return 0   # Home Assistant is starting up
        for e in due:
            state = there.get(e["id"])
            over, on = datetime.fromisoformat(e["until"]) <= now, state is not None and state.get("state") == "on"
            try:
                if state is not None and (e["off"] if over else on):
                    _switch(siris, state["entity_id"], over, "schedules: a skipped day is over" if over else "schedules: you asked to skip this day")
                    done += 1
            except Exception:  # noqa: BLE001 - the next check tries again
                logger.warning("Couldn't switch a skipped schedule %s", "back on" if over else "off", exc_info=True)
                continue
            if over or not on:   # done with, deleted, or paused by hand meanwhile
                rows = [r for r in rows if r["id"] != e["id"]]
            else:
                rows = [{**r, "off": True} if r["id"] == e["id"] else r for r in rows]
            siris.state.set(SKIPS, rows)
    return done


def change(siris: "SirisAI", action: str, automation_id: str, day: str | None = None) -> dict[str, Any]:
    """What the `schedule_change` tool does."""
    if action == "skip":
        return skip(siris, automation_id, date.fromisoformat(day) if day else None)
    row = _own(siris, automation_id)
    if action == "unskip":
        kept = skipping(siris).get(row["id"])
        if kept is None:
            return {"message": "It wasn't being skipped."}
        if kept["off"]:
            _switch(siris, row["entity_id"], True, "schedules: you took back a skipped day")
        forget_skip(siris, row["id"])
        return {"what": row["what"], "message": f"Okay, it'll run as usual: {_short(row['what'])}."}
    if action not in ("pause", "resume"):
        raise ValueError("action is pause, resume, skip or unskip.")
    on = action == "resume"
    was = row["on"]
    _switch(siris, row["entity_id"], on, f"schedules: you asked to {action} it")
    forget_skip(siris, row["id"])
    if was == on:
        return {"message": f"It was already {'on' if on else 'paused'}: {_short(row['what'])}."}
    return {"changed": row["id"], "what": row["what"], "message": f"Okay, that's {'on again' if on else 'paused until you say to start it again'}: {_short(row['what'])}."}


# ---- another time ----

def move(siris: "SirisAI", automation_id: str, at: str) -> dict[str, Any]:
    """Another time of day for one that runs at a set time. Everything else about it is kept as it is in Home Assistant."""
    from app.automations import guard

    row, client = _own(siris, automation_id), getattr(siris.tools.get("home_assistant_create_automation"), "_client", None)
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(at).strip())
    if m is None or client is None:
        raise ValueError("Give the time as HH:MM, in 24 hours.")
    config = client.get_automation(row["id"])
    key = "triggers" if "triggers" in config else "trigger"
    triggers = config.get(key)
    triggers = [triggers] if isinstance(triggers, dict) else list(triggers or [])
    timed = [t for t in triggers if (t.get("platform") or t.get("trigger")) == "time" and isinstance(t.get("at"), str)]
    if len(triggers) != 1 or len(timed) != 1:
        raise ValueError("That one doesn't run at a set time, so I can't move it.")
    guard.check(config.get("actions") or config.get("action") or [])
    before, new = timed[0]["at"][:5], f"{int(m[1]):02d}:{m[2]}"
    ends, name = _ENDS.search(str(config.get("alias") or row["what"])), str(config.get("alias") or row["what"])
    if ends:
        name = f"{name[:ends.start('at')]}{spoken_time(int(m[1]), int(m[2]))}"
    client.save_automation(row["id"], {**{k: v for k, v in config.items() if k != "id"}, "alias": name, key: [{**timed[0], "at": f"{new}:00"}]})
    from app.cortex import plans

    with _lock:
        siris.state.set(plans.KEY, [{**e, "what": name} if e["id"] == row["id"] else e for e in siris.state.get(plans.KEY) or []])
        forget = skipping(siris).get(row["id"])
    if forget and not forget["off"]:   # the day off was worked out from the old time
        forget_skip(siris, row["id"])
        skip(siris, row["id"], date.fromisoformat(forget["day"]))
    return {"moved": row["id"], "was": before, "at": new, "what": name, "message": f"Done, it's at {spoken_time(int(m[1]), int(m[2]))} now: {_short(name)}."}


def moving(name: str, at: str) -> str:
    """What the OK is asked for, as app/voice/confirmations.py puts it."""
    hour, _, minute = at.partition(":")
    ends = _ENDS.search(name)
    was = f" instead of {ends.group('at')}" if ends else ""
    return f"{_short(name)} at {spoken_time(int(hour), int(minute or 0))}{was}, {ends.group('days') if ends else 'from now on'}"


# ---- from the words ----

_WHEN = rf"(?:today|tonight|tomorrow(?: (?:morning|afternoon|evening|night))?|this (?:morning|afternoon|evening)|(?:on |this |next )?{_DAY}|just (?:this )?once|(?:just )?this once)"
_KIND = r"(?:schedules?|automations?|routines?|rules?|timers?)"
_SWITCH = re.compile(rf"^(?P<verb>pause|disable|suspend|turn off|switch off|stop|resume|restart|unpause|enable|turn on|switch on|start) (?:the |my )?(?P<what>.+?) (?P<kind>{_KIND})(?: (?:again|for now))*$", re.I)
_SKIP = re.compile(rf"^(?:skip|leave out|miss) (?:(?P<day>today|tonight|tomorrow|this (?:morning|evening)|{_DAY})(?: (?:morning|night|evening|afternoon))?(?:'s)? )?(?:the |my )?(?P<what>.+?)(?: {_KIND})?(?: (?P<day2>{_WHEN}))?$", re.I)
_DONT = re.compile(rf"^(?:don't|do not) (?P<what>(?:turn|switch|open|close|run|play|start|dim|set|put|lock) .+?) (?P<day>{_WHEN})$", re.I)
_UNSKIP = re.compile(rf"^(?:don't|do not) skip (?:the |my )?(?P<what>.+?)(?: {_KIND})?(?: (?P<day>{_WHEN}))?(?: after all)?$|^(?:un-?skip|put back) (?:the |my )?(?P<what2>.+?)(?: {_KIND})?$", re.I)
_MOVE = re.compile(rf"^(?:change|move|set|make|shift|put) (?:the |my )?(?P<what>.+?)(?P<kind> {_KIND})?(?: (?:come|go|turn) (?P<way>on|off))? (?:to|at|for|run at|be at) (?P<at>{_CLOCK}|midnight|noon|midday)(?: (?P<part>in the (?:morning|afternoon|evening)|at night))?(?: instead| from now on)*$", re.I)


def _mine(siris: "SirisAI", words: str) -> list[dict[str, Any]]:
    from app.cortex import plans

    return [r for r in plans.find(siris, re.sub(rf"\b{_KIND}\b", " ", words, flags=re.I)) if r["kind"] == "every"]


def _date(siris: "SirisAI", said: str | None, row: dict[str, Any]) -> date:
    """The day that's meant. "Tonight" for one at half past midnight is tomorrow's date; no day is the next time it runs."""
    zone = clock.get_zone(siris.settings.timezone)
    local, said = datetime.now(UTC).astimezone(zone), re.sub(r"^(?:on|this|next) (?=\w+day)", "", (said or "").lower())
    ends = _ENDS.search(row["what"])
    at = _time(ends.group("at")) if ends else None
    if said.startswith("tomorrow"):
        return local.date() + timedelta(days=1 + (1 if at and at[0] < 5 and "night" in said else 0))
    if said in _NAMES:
        return local.date() + timedelta(days=(_NAMES.index(said) - local.weekday()) % 7)
    if said in ("tonight", "this evening"):
        return local.date() + timedelta(days=1 if at and at[0] < 5 and local.hour >= 5 else 0)
    if said and "once" not in said or at is None:
        return local.date()
    days = _days(ends.group("days"))[0] if ends else []
    for extra in range(9):
        d = local.date() + timedelta(days=extra)
        if (not days or _NAMES[d.weekday()][:3] in days) and (extra or (at[0], at[1]) > (local.hour, local.minute)):
            return d
    return local.date()


def _pick(rows: list[dict[str, Any]], step: Any) -> "QuickPlan | Question | None":
    from app.cortex.clarify import Option, Question
    from app.cortex.plans import _small
    from app.cortex.quick import QuickPlan

    if not rows or len(rows) > 5:
        return None
    if len(rows) == 1:
        return QuickPlan(*step(rows[0]))
    options = [Option(_small(r["what"]), *step(r)) for r in rows]
    return Question(options, text=f"Which one: {', '.join(o.label for o in options[:-1])}, or {options[-1].label}?")


def plan(siris: "SirisAI", text: str) -> "QuickPlan | Question | None":
    """"Pause the porch light schedule", "skip tomorrow's heater", "change the heater schedule to 6:30"."""
    from app.cortex.clarify import Option, Question
    from app.cortex.quick import QuickPlan

    if siris.tools.get("schedule_change") is None:
        return None

    def own(r: dict[str, Any]) -> str:
        return str(r["id"]).partition(":")[2]

    if m := _UNSKIP.match(text):
        off = skipping(siris)
        return _pick([r for r in _mine(siris, m.group("what") or m.group("what2")) if own(r) in off], lambda r: ("schedule_change", {"action": "unskip", "automation_id": own(r)}, None))
    if m := _SWITCH.match(text):
        on = m.group("verb").lower() in ("resume", "restart", "unpause", "enable", "turn on", "switch on", "start")
        rows = _mine(siris, m.group("what"))
        rows = [r for r in rows if r["on"] != on] or rows   # the one it can mean
        return _pick(rows, lambda r: ("schedule_change", {"action": "resume" if on else "pause", "automation_id": own(r)}, None))
    if m := _SKIP.match(text) or _DONT.match(text):
        said = m.group("day") or m.groupdict().get("day2")
        found = _pick(_mine(siris, m.group("what")), lambda r: ("schedule_change", {"action": "skip", "automation_id": own(r), "day": _date(siris, said, r).isoformat()}, None))
        if found is not None or not text.lower().startswith(("don't", "do not")):
            return found
    if (m := _MOVE.match(text)) and siris.tools.get("schedule_move") is not None:
        rows = [r for r in _mine(siris, f"{m.group('what')} {m.group('way') or ''}") if _ENDS.search(r["what"])]
        if len(rows) != 1 or not (m.group("kind") or m.group("way") or re.search(r"[ap]\.?m|:|o'?clock|midnight|noon|midday", m.group("at"), re.I)):
            return None   # "set the heater to 21" is degrees
        row, was = rows[0], _time(_ENDS.search(rows[0]["what"]).group("at"))   # type: ignore[union-attr]

        def step(hour: int, minute: int) -> tuple[str, dict[str, Any], str]:
            return "schedule_move", {"automation_id": own(row), "at": f"{hour:02d}:{minute:02d}", "name": row["what"]}, f"Done, it's at {spoken_time(hour, minute)} now: {_short(row['what'])}."

        at = _time(m.group("at"), m.group("part") or "")
        if at is not None:
            return QuickPlan(*step(*at))
        bare = _time(f"{m.group('at')} am")
        if bare is None or was is None:
            return None
        near = [bare, (bare[0] + 12, bare[1])]
        same = [t for t in near if (t[0] < 12) == (was[0] < 12)]   # "to 6:30", for one at 6 am: the morning
        if abs((same[0][0] * 60 + same[0][1]) - (was[0] * 60 + was[1])) <= 180:
            return QuickPlan(*step(*same[0]))
        return Question([Option(f"{spoken_time(*t)} in the {'morning' if t[0] < 12 else 'evening'}", *step(*t)) for t in near], text=f"{spoken_time(*near[0])} or {spoken_time(*near[1])}?")
    return None


# ---- told something at a set time ----

TELL, TELL_IF = "Tell you: ", "Tell you if: "
_ASK = re.compile(r"^(?:tell me|let me know|give me|say|read me|remind me)(?: about)? (?P<what>.+)$", re.I)
_TOLD = ("weather_", "calendar_", "home_assistant_", "planned_actions", "list_reminders", "home_controls")   # never mail, money or health: this goes out as a notification


def _question(what: str) -> tuple[str, bool]:
    """("will it rain today", only when it's a yes) from "if it's going to rain"."""
    what = what.strip(" ,?.")
    if m := re.match(r"^(?P<if>if|whether) (?P<rest>.+)$", what, re.I):
        rest = re.sub(r"^i (need|should|have)\b", lambda k: {"need": "do i need", "should": "should i", "have": "do i have"}[k.group(1).lower()], m.group("rest"), flags=re.I)
        rest = re.sub(r"^it(?:'s| is) (going to|likely to|meant to)\b", r"is it \1", re.sub(r"^it(?:'ll| will)\b", "will it", rest, flags=re.I), flags=re.I)
        rest = re.sub(r"^(the .+?) (is|are) ", r"\2 \1 ", rest, flags=re.I)
        return rest, m.group("if").lower() == "if"
    if m := re.match(r"^(?P<w>how \w+|what) it (?P<v>will|is)\b(?P<e>.*)$", what, re.I):
        return f"{m.group('w')} {m.group('v')} it{m.group('e')}", False
    if m := re.match(r"^(?P<w>what|when|how) (?P<s>the .+?|it|my .+?) (?P<v>is|are|will be)(?P<e>.*)$", what, re.I):
        return f"{m.group('w')} {m.group('v')} {m.group('s')}{m.group('e')}", False
    return (f"what's {what}" if re.match(r"^(?:the|my|today's|tomorrow's) ", what, re.I) else what), False


def _answers(siris: "SirisAI", question: str) -> Any:
    """How it would be answered, when that's quick, only reads and may go in a notification. None otherwise."""
    from app.cortex import instant
    from app.plugins.base import ToolPermission

    found = instant.match(siris, question)
    if found is None or not found.calls:
        return None
    tools = [siris.tools.get(name) for name, _ in found.calls]
    ok = all(name.startswith(_TOLD) and (t is None or t.permission is ToolPermission.READ) for t, (name, _) in zip(tools, found.calls, strict=True))
    return found if ok else None


def tell(siris: "SirisAI", text: str, now: datetime | None = None) -> "QuickPlan | Question | None":
    """"Tell me the weather every weekday at 7am", "every night at 9 tell me what's on tomorrow"."""
    from app.cortex import dated

    if not re.search(r"\b(?:every|each|daily|weekdays|weekends|always)\b", text, re.I) or not re.search(r"\b(?:tell me|let me know|give me|say|read me)\b", text, re.I):
        return None
    plain = re.sub(r"\b(?:on )?(weekdays|weekends)\b", lambda k: f"every {k.group(1)[:-1]}", re.sub(r"\balways\b", " ", text, flags=re.I), flags=re.I) if "every" not in text.lower() else text
    m = _ASK.match(plain)
    said = dated.take(m.group("what") if m else plain)
    if said is None or "time" not in said.got or not {"every", "everypart"} & set(said.got):
        return None
    got = dict(said.got)
    if not m and not (m := _ASK.match(said.rest)):
        return None
    what = said.rest if said.rest and not _ASK.match(said.rest) else m.group("what")
    if day := got.pop("day", None):   # "what's on tomorrow": part of what's asked
        what = f"{what} {day}"
    question, only_if = _question(what)
    if _answers(siris, question) is None:
        question = f"{question} today"   # "what's on my calendar", every morning
        if _answers(siris, question) is None:
            return None
    about = re.sub(r"\bmy\b", "your", re.sub(r"\bi\b", "you", what, flags=re.I), flags=re.I)
    return dated._build(siris, got, f"{TELL_IF if only_if else TELL}{question}", f"Okay, I'll tell you {about}", "", now or datetime.now(UTC), False)  # noqa: SLF001


def due(siris: "SirisAI", message: str) -> str | None:
    """What a due reminder says. The answer, for one that holds a question; None when there's nothing to tell."""
    from app.cortex import instant

    only_if = message.startswith(TELL_IF)
    if not only_if and not message.startswith(TELL):
        return message
    question = message.removeprefix(TELL_IF if only_if else TELL)
    try:
        found = _answers(siris, question)
        said = instant.answer(siris, found, lambda name, args: siris.run_tool(name, args, trigger="reminder: something to tell you"))[0] if found else None
    except Exception:  # noqa: BLE001 - said below
        logger.info("Couldn't answer a scheduled question", exc_info=True)
        said = None
    if said is None:
        return f"I couldn't find out just now: {question}"
    return None if only_if and re.match(r"(?:no\b|not\b|unlikely|probably not|it (?:isn't|may not)|nothing|there's no)", said, re.I) else said


def _bare(text: str) -> str:
    """Without its days and times."""
    from app.cortex import dated

    said = dated.take(text)
    return said.rest if said and said.rest else text


def stop_telling(siris: "SirisAI", text: str) -> "QuickPlan | None":
    """"Stop telling me the weather every morning"."""
    from app.cortex import plans
    from app.cortex.quick import QuickPlan

    m = re.match(r"^(?:stop|don't|do not|quit) tell(?:ing)? me (?:about )?(?P<what>.+)$", text, re.I)
    if m is None or siris.tools.get("cancel_reminder") is None:
        return None
    wanted = plans._words(re.sub(r"\b(?:if|whether|what|what's|it's|is|going)\b", " ", _bare(m.group("what")), flags=re.I))  # noqa: SLF001
    rows = [r for r in siris.reminders.list_pending() if r["message"].startswith((TELL, TELL_IF)) and wanted and wanted <= plans._words(r["message"])]  # noqa: SLF001
    return QuickPlan("cancel_reminder", {"reminder_id": rows[0]["id"]}, "Okay, I won't tell you that any more.") if len(rows) == 1 else None


__all__ = ["change", "check", "daily", "due", "forget_skip", "move", "plan", "skip", "skipping", "stop_telling", "tell"]
