"""So long before or after something, without the model (4.111.0).

"Turn on the heater 30 minutes before I wake up", "the hall light on when my alarm goes off", "turn off the porch light an
hour after sunset", "wake me an hour before my first meeting". What it's measured from is found first: your alarm here,
Home Assistant's own sun, or something in your calendar. The time is worked out once and said, so if the alarm or the
meeting moves afterwards, this doesn't move with it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex.instant import Instant, _rx

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_LEN = r"(?P<len>\d{1,3} ?(?:min(?:ute)?|hour|hr)s?|half an hour|a quarter of an hour|an hour(?: and a half)?|(?:two|three|five|ten|fifteen|twenty|thirty|forty[- ]five) (?:minutes?|hours?))"
_ALARM = r"(?:i (?:wake|get) up|i(?:'m| am) (?:due|meant|supposed) to (?:wake|get) up|my (?:next )?alarm(?: (?:goes off|rings|is set for))?)"
_SUN = r"(?:(?:the )?sun ?(?:sets?|rises?|goes down|comes up)|sunset|sunrise|it gets dark)"
_SHAPES = [re.compile(rf"^(?P<do>.+?),? {_LEN} (?P<way>before|after) (?P<what>.+)$", re.I), re.compile(rf"^{_LEN} (?P<way>before|after) (?P<what>[^,]+), ?(?P<do>.+)$", re.I),
           re.compile(rf"^(?P<do>.+?),? (?:when|as soon as) (?P<what>{_ALARM})$", re.I), re.compile(rf"^(?:when|as soon as) (?P<what>{_ALARM}),? (?P<do>.+)$", re.I)]
_WAKE = re.compile(r"^(?:wake me(?: up)?|get me up|set (?:an|my) alarm(?: for)?)$", re.I)
_NO_ALARM = _rx(rf"(?:turn|switch|put|start|open|play|set|run)\b.+? (?:{_LEN} (?:before|after)|when|as soon as) {_ALARM}")
FAR = timedelta(days=2)


def _span(said: str) -> timedelta | None:
    from app.cortex import jot

    if re.fullmatch(r"a quarter of an hour", said, re.I):
        return timedelta(minutes=15)
    return jot.length(said)


def alarm(siris: "SirisAI", now: datetime) -> dict[str, Any] | None:
    from app.cortex import dated, jot

    return min((r for r in siris.reminders.list_pending() if r["message"] in dated.ALARMS and jot._due(r) > now), key=jot._due, default=None)  # noqa: SLF001


def _event(siris: "SirisAI", what: str, now: datetime) -> tuple[datetime, str] | None:
    """The one event those words are; "my first meeting" is the first with a time in the next day that has one."""
    from app.cortex import diary

    if getattr(siris, "calendar", None) is None:
        return None
    zone = clock.get_zone(siris.settings.timezone)
    what = re.sub(r" (?:starts|begins)$", "", what, flags=re.I)
    first = re.fullmatch(r"my (?:first|next) (?P<kind>meeting|appointment|event|thing)(?P<day> tomorrow| today)?", what, re.I)
    if first:
        rows = [e for e in siris.calendar.events_between(now, now + FAR) if len(str(e.get("start") or "")) > 10 and diary._start(e, zone) > now]  # type: ignore[union-attr]  # noqa: SLF001
        if first.group("day"):
            day = now.astimezone(zone).date() + timedelta(days=1 if "tomorrow" in first.group("day").lower() else 0)
            rows = [e for e in rows if diary._start(e, zone).astimezone(zone).date() == day]  # noqa: SLF001
    else:
        rows = diary._which([e for e in diary._events(siris, re.sub(r"^(?:the|my) ", "", what, flags=re.I), now, None) if len(str(e["start"])) > 10])  # noqa: SLF001
        if len(rows) != 1:
            return None
    e = min(rows, key=lambda x: diary._start(x, zone), default=None)  # noqa: SLF001
    return (diary._start(e, zone).astimezone(UTC), str(e["summary"]).strip()) if e else None  # noqa: SLF001


def when(siris: "SirisAI", what: str, now: datetime) -> tuple[datetime, str] | None:
    """(the moment, what to call it)."""
    from app.cortex import clarify, jot

    if re.fullmatch(_ALARM, what, re.I):
        r = alarm(siris, now)
        return (jot._due(r), "your alarm") if r else None  # noqa: SLF001
    if re.fullmatch(_SUN, what, re.I):
        rising = re.search(r"ris|comes up", what, re.I) is not None
        sun = next((s for s in clarify.states(siris) if s["entity_id"] == "sun.sun"), None)
        if sun is None:
            return None
        return datetime.fromisoformat(str(sun["attributes"]["next_rising" if rising else "next_setting"]).replace("Z", "+00:00")), "sunrise" if rising else "sunset"
    return _event(siris, what, now)


def plan(siris: "SirisAI", text: str, doing: Any, now: datetime | None = None) -> "QuickPlan | None":
    """`doing(text)` plans one command (app/cortex/quick.py)."""
    from app.cortex import dated, later
    from app.cortex.quick import QuickPlan

    if re.match(r"^(?:remind|tell|let) ", text, re.I) or re.search(r"\b(?:every|always|each)\b", text, re.I):
        return None
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    for shape in _SHAPES:
        m = shape.match(text)
        if m is None:
            continue
        do, said = m.group("do").strip(" ,"), m.groupdict()
        span = _span(said["len"]) if said.get("len") else timedelta()
        wake = _WAKE.match(do) is not None
        if span is None or wake and re.fullmatch(_ALARM, m.group("what"), re.I):
            continue
        step = None if wake else doing(do)
        if not wake and (not isinstance(step, QuickPlan) or step.tool not in later.SWITCHING):
            continue
        found = when(siris, m.group("what").strip(), now)
        if found is None:
            continue
        at = found[0] - span if (said.get("way") or "before").lower() == "before" else found[0] + span
        if at <= now:
            continue
        how = f"{said['len']} {said['way'].lower()} {found[1]}" if said.get("len") else f"with {found[1]}"
        if wake:
            if siris.tools.get("set_reminder") is None:
                return None
            there = at.astimezone(zone)
            return QuickPlan("set_reminder", {"message": dated.ALARMS[1], "at": there.strftime("%Y-%m-%dT%H:%M")},
                             f"Okay, I'll wake you {dated._said_at(at, now, zone)}, {how}. {dated.NOT_AN_ALARM}")  # noqa: SLF001
        if step is None or siris.tools.get("do_later") is None or at - now > later.FURTHEST:
            return None
        out = later._wait(siris, step, at, do, now)  # noqa: SLF001
        out.reply = f"{(out.reply or '').rstrip('.')}, {how}."
        return out
    return None


_REMIND = [re.compile(rf"^remind me (?P<w>to|about) (?P<do>.+?) {_LEN} before (?P<what>.+)$", re.I), re.compile(rf"^remind me {_LEN} before (?P<what>.+?)(?: (?P<w>to|about) (?P<do>.+))?$", re.I)]


def remind(siris: "SirisAI", text: str, now: datetime | None = None) -> "QuickPlan | None":
    """"Remind me to leave 30 minutes before the dentist" (4.112.0)."""
    from app.cortex import dated
    from app.cortex.quick import QuickPlan

    if siris.tools.get("set_reminder") is None:
        return None
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    for shape in _REMIND:
        m = shape.match(text)
        span = _span(m.group("len")) if m else None
        found = when(siris, m.group("what").strip(), now) if m and span else None
        if m is None or span is None or found is None or found[0] - span <= now:
            continue
        do, at = m.group("do"), found[0] - span
        there = f"{at.astimezone(zone):%Y-%m-%dT%H:%M}"
        starts = f"{found[1]} is at {f'{found[0].astimezone(zone):%-I:%M %p}'.replace('AM', 'am').replace('PM', 'pm')}"
        message = f"{do[0].upper()}{do[1:]} ({starts})" if do else starts[0].upper() + starts[1:]
        about = f" {m.group('w').lower()} {re.sub(r'\bmy\b', 'your', do, flags=re.I)}" if do else ""
        return QuickPlan("set_reminder", {"message": message, "at": there}, f"Okay, I'll remind you{about} {dated._said_at(at, now, zone)}, {m.group('len')} before {found[1]}.")  # noqa: SLF001
    return None


_GO = r"(?:leave|go|head off|set off|get going|head out|be out the door|walk out the door)"
_LEAVE = _rx(rf"(?:when|what time) (?:should|do|must|will|would) (?:i|we) (?:need to |have to |want to )?{_GO}(?: (?:home|here))? (?:for|to get to|to make) (?P<what>.+?)"
             rf"|how long (?:until|till|before|have (?:i|we) got (?:until|till|before)|do (?:i|we) have (?:until|till|before)) (?:i|we) (?:need to|have to|should|must) {_GO}(?: (?:home|here))? (?:for|to get to|to make) (?P<what3>.+?)"
             r"|how long (?:will it take(?: (?:me|us))?|does it take|is it|is the drive) (?:to get )?to (?P<what2>.+?)")
_LEAVE_NEXT = _rx(rf"(?:when|what time) (?:should|do|must) (?:i|we) (?:need to |have to )?{_GO}(?: (?:home|here|next|today|this morning|this afternoon))?|how long (?:until|till|before|have (?:i|we) got (?:until|till|before)|do (?:i|we) have (?:until|till|before)) (?:i|we) (?:need to|have to|should|must) {_GO}|do (?:i|we) need to {_GO} (?:yet|soon|now)")


def _leave(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"When should I leave for the dentist?" (4.112.0): where the event is, and the drive there."""
    from app.cortex import diary

    if getattr(siris, "calendar", None) is None:
        return None
    now, zone = datetime.now(UTC), clock.get_zone(siris.settings.timezone)
    found = _event(siris, (m.group("what") or m.group("what2") or m.group("what3")).strip(), now)
    if found is None:
        return None
    at, title = found
    e = next((e for e in siris.calendar.events_between(at - timedelta(minutes=1), at + timedelta(minutes=1))   # type: ignore[union-attr]
              if str(e.get("summary") or "").strip() == title and diary._start(e, zone).astimezone(UTC) == at), None)  # noqa: SLF001
    return Instant([], lambda: _go(siris, e or {"summary": title}, at, now, zone, "drive" if m.group("what2") else "left" if m.group("what3") else "go"))


def _leave_next(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """"When do I need to leave?" (4.130.0): for the next thing today, or tomorrow morning, that's somewhere to go."""
    from app.cortex import diary
    from app.household import places

    if getattr(siris, "calendar", None) is None:
        return None
    now, zone = datetime.now(UTC), clock.get_zone(siris.settings.timezone)
    rows = [e for e in siris.calendar.events_between(now, now + timedelta(hours=18)) if len(str(e.get("start") or "")) > 10 and diary._start(e, zone) > now]  # type: ignore[union-attr]  # noqa: SLF001
    rows.sort(key=lambda e: diary._start(e, zone))  # noqa: SLF001
    e = next((e for e in rows if places.for_event(siris, e) is not None), None)
    if e is None:
        named = f" {rows[0]['summary']} is {diary_time(diary._start(rows[0], zone).astimezone(UTC), now, zone)}, with no place on it that I know." if rows else ""  # noqa: SLF001
        return Instant([], lambda: f"There's nothing coming up that I know the way to.{named}")
    at = diary._start(e, zone).astimezone(UTC)  # noqa: SLF001
    return Instant([], lambda: _go(siris, e, at, now, zone, "left" if m.group(0).lower().startswith("how long") else "go"))


def _go(siris: "SirisAI", e: dict[str, Any], at: datetime, now: datetime, zone: Any, asked: str) -> str:
    from app.cortex import places as said_places
    from app.cortex.phones import WHO_ARE_YOU, _long
    from app.household import getting_there, places

    title = str(e.get("summary") or "").strip()
    starts = f"{title} is {diary_time(at, now, zone)}"
    end = places.for_event(siris, e)
    if end is None:
        where, known_as = str(e.get("location") or "").strip(), _plain_title(title)
        tell = f", or tell me the suburb, like \"the {known_as} is in Geelong\"" if said_places._ONE.match(f"the {known_as}") else ""  # noqa: SLF001
        return f"{starts}, but I don't know where {'that' if not where else where.splitlines()[0][:60]} is. Add the street address to it{tell}."
    if getattr(siris, "_home_assistant_client", None) is None:
        return f"{starts}. I need Home Assistant to know where you're starting from."
    try:
        found = getting_there.trip(siris, end=end, compare=False)
    except ValueError:
        return f"{starts}. {WHO_ARE_YOU}"
    if found["there"]:
        return f"You're there already. {starts}."
    if found["minutes"] is None:
        if found["at"] is None and found["km"] is None:
            return f"{starts}. I can't tell where you are: your phone isn't sharing its location with Home Assistant."
        if found["km"] is not None:
            return f"{starts}, and it's too far to drive to."
        waze = "Waze didn't answer" if siris.settings.leave_by == "waze" else "\"When to leave\" isn't set to waze in SirisAI's settings"
        return f"{starts}. I couldn't place its address on the map, and {waze}, so I can't say how long the drive is."
    minutes, extra = found["minutes"], siris.settings.leave_by_extra_minutes
    go = at - timedelta(minutes=minutes + extra)
    drive = f"about {_long(minutes)} by car" + (" in the traffic now" if found["traffic"] else ", going by the distance")
    if go <= now:
        return f"Now: it's {drive}, and {starts}."
    starts += _in_between(siris, e, go, at, now, zone)
    spare = f", with {extra} to spare" if extra else ""
    if asked == "drive":
        return f"{drive[0].upper()}{drive[1:]}. Leave {diary_time(go, now, zone)}. {starts}."
    if asked == "left" and go - now < timedelta(hours=12):
        left = round((go - now).total_seconds() / 60)
        return f"{_long(left)[0].upper()}{_long(left)[1:]}: leave {diary_time(go, now, zone)}. It's {drive}{spare}, and {starts}."
    return f"Leave {diary_time(go, now, zone)}: {drive}{spare}. {starts}."


def _in_between(siris: "SirisAI", e: dict[str, Any], go: datetime, at: datetime, now: datetime, zone: Any) -> str:
    """Something else you'll be at when it's time to go (NEXT_VERSION), said with a full stop before it."""
    from app.cortex import diary
    from app.household import places

    title, last = str(e.get("summary") or "").strip(), None
    for row in siris.calendar.events_between(now, at):   # type: ignore[union-attr]
        if len(str(row.get("start") or "")) <= 10 or not row.get("end") or str(row.get("summary") or "").strip() == title:
            continue   # all day, or itself
        start = diary._start(row, zone).astimezone(UTC)  # noqa: SLF001
        end = diary._start({"start": row["end"]}, zone).astimezone(UTC)  # noqa: SLF001
        if start < at and end > now and (last is None or end > last[1]):
            last = (row, end, start)
    if last is None:
        return ""
    row, end, _ = last
    name = str(row["summary"]).strip()
    if end > go:
        return f". But {name} runs until {_clock_at(end, zone)}"
    return f". That's from where you are now, and {name} comes first" if places.for_event(siris, row) is not None else ""


def _clock_at(at: datetime, zone: Any) -> str:
    from app.cortex.instant import _clock

    return _clock(at.astimezone(zone))


def _plain_title(title: str) -> str:
    return re.sub(r"\b(?:appointment|visit|meeting|check-?up|with .*)$", "", title, flags=re.I).strip().lower() or "place"


def diary_time(at: datetime, now: datetime, zone: Any) -> str:
    from app.cortex import dated

    return dated._said_at(at, now, zone)  # noqa: SLF001


_SHIFT = re.compile(rf"^(?:wake me(?: up)?|get me up|(?:make|move|set|push|bring) (?:my|the) alarm)(?: (?:back|forward))?(?: by)? {_LEN} (?P<way>earlier|later|sooner)(?P<day> tomorrow| today| on \w+)?$|"
                    rf"^(?:wake me(?: up)?|get me up|(?:make|move|set) (?:my|the) alarm)(?P<day2> tomorrow)? {_LEN.replace('<len>', '<len2>')} (?P<way2>earlier|later|sooner)$", re.I)


def shift(siris: "SirisAI", text: str, now: datetime | None = None) -> "QuickPlan | None":
    """"Wake me up 30 minutes earlier tomorrow": a repeating alarm moves just this once when a day is named."""
    from app.cortex import change, dated, jot

    m = _SHIFT.match(text)
    if m is None or siris.tools.get("change_reminder") is None:
        return None
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    rows = [r for r in siris.reminders.list_pending() if r["message"] in dated.ALARMS and jot._due(r) > now]  # noqa: SLF001
    day = (m.group("day") or m.group("day2") or "").strip().lower()
    if day in ("tomorrow", "today"):
        on = now.astimezone(zone).date() + timedelta(days=day == "tomorrow")
        rows = [r for r in rows if jot._due(r).astimezone(zone).date() == on]  # noqa: SLF001
    span = _span(m.group("len") or m.group("len2"))
    if len(rows) != 1 or span is None or day.startswith("on ") or rows[0].get("repeat") and not day:
        return None
    at = jot._due(rows[0]) + (span if (m.group("way") or m.group("way2")).lower() == "later" else -span)  # noqa: SLF001
    found = change._step(siris, rows[0], at, now, once=bool(day)) if at > now else None  # noqa: SLF001
    if found is not None:
        found.reply = (found.reply or "").replace(f": {rows[0]['message']}.", ".").replace(", moved to", ", your alarm's moved to")
    return found


def _none(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if siris.tools.get("do_later") is None or alarm(siris, datetime.now(UTC)) is not None:
        return None
    return Instant([], lambda: "You haven't set an alarm with me, and I can't see your phone's own. Give me the time instead, such as \"at 6:30 tomorrow\".")


SHAPES = [("no alarm", _NO_ALARM, _none), ("when to leave", _LEAVE, _leave), ("when to leave next", _LEAVE_NEXT, _leave_next)]

__all__ = ["SHAPES", "alarm", "plan", "remind", "shift", "when"]
