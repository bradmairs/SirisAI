"""Adding, moving and removing calendar events without the model (4.91.0).

"Add dentist to my calendar on Friday at 3pm", "move my dentist appointment to 4", "cancel my haircut on Saturday". The
time is worked out as for reminders (app/cortex/dated.py, change.py) and always said back. Moving and removing name one
event that's really in the calendar and wait for your OK; with no such event, or anything left over, it's the model's.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex import change, dated, jot, later
from app.cortex.clarify import Option, Question
from app.plugins.builtin import calendar as tools

if TYPE_CHECKING:
    from app.core.siris import SirisAI
    from app.cortex.quick import QuickPlan

_CAL = re.compile(r" (?:to|in|into|on|onto|from|off|out of) (?:(?:my|the|our) )?(?:calendar|diary|schedule)\b", re.I)
_ADD = re.compile(r"^(?P<verb>add|put|pop|chuck|stick|create|make|set up|schedule|pencil in|book in|book) (?:me )?(?P<rest>.+)$", re.I)
_EVENT = re.compile(r"^(?:an? |the )?(?:(?:calendar )?(?:event|entry)(?: (?:called|named|for))?|(?P<kept>appointment|meeting))\b", re.I)
_FOR = re.compile(rf"(?:,| for| lasting) (?P<len>{jot.LENGTH})(?=$|,? )", re.I)
_CLOCK = r"\d{1,2}(?:[:.][0-5]\d)?"
_RANGE = re.compile(rf"(?:\bfrom |\bat )?\b(?P<a>{_CLOCK}) ?(?P<ah>[ap]\.?m\.?)? ?(?:to|till|until|-) ?(?P<b>{_CLOCK}) ?(?P<bh>[ap]\.?m\.?)?(?=$|,? )", re.I)
_BY = re.compile(rf"^(?:move|push|shift|bring) (?P<what>.+?) (?P<way>back|forward|later|earlier)?(?: ?by)? ?(?P<span>{change._SPAN})(?: (?P<way2>later|earlier))?$", re.I)  # noqa: SLF001
_DROP = re.compile(r"^(?:cancel|delete|remove|take|clear|scrap) (?P<what>.+?)(?: off| out)?$", re.I)
_NOT_EVENTS = re.compile(r"\b(?:reminder|alarm|timer|light|lights|lamp|list|order|subscription|automation|routine|download|email|scene|protocol|heater|volume|temperature)s?\b", re.I)
_SOCIAL = re.compile(r"\b(?:lunch|dinner|breakfast|brunch|coffee|drinks|catch[- ]?up|appointment|meeting|party|haircut|dentist|doctor|physio|vet|interview|inspection|golf|tennis|football|movies|bbq|barbecue|wedding|birthday)\b", re.I)
_WITH = re.compile(r"^(?:an? |the )?(?:lunch|dinner|breakfast|brunch|coffee|drinks|catch[- ]?up|meeting|golf|tennis) with \w", re.I)
_SEEN_BY = re.compile(r"^(?:an? |the |my )?(?:haircut|dentist|doctor|physio|vet|gp|massage|optometrist|car service|check[- ]?up)\b", re.I)   # NEXT_VERSION
_IT = re.compile(r"^(?:it|that|this|that one|that (?:appointment|meeting|event))$", re.I)
SOON = timedelta(days=180)


def _title(text: str) -> str:
    text = re.sub(r"^(?:an? |the |my |our )", "", re.sub(r" (?:for|on)$", "", text.strip(" ,"), flags=re.I), flags=re.I)
    return text[:1].upper() + text[1:]


def _clock_hours(text: str, half: str | None) -> tuple[int, int] | None:
    h, _, m = text.replace(".", ":").partition(":")
    hour, minute = int(h), int(m or 0)
    if hour > 23 or (half and not 1 <= hour <= 12):
        return None
    return (hour % 12 + (12 if half and half.lower().startswith("p") else 0) if half else hour), minute


def _add(siris: "SirisAI", text: str, now: datetime) -> "QuickPlan | Question | None":
    from app.cortex.quick import QuickPlan

    said_calendar = bool(_CAL.search(text))
    m = _ADD.match(_CAL.sub("", text, count=1))
    if m is None or (_NOT_EVENTS.search(text) and not said_calendar):
        return None
    rest, verb = m.group("rest"), m.group("verb").lower()
    event = _EVENT.match(rest)
    if not said_calendar and (verb in ("add", "put in", "put", "schedule", "pencil in") or verb == "book" and _WITH.match(rest)) and (not event or verb == "book") and _SOCIAL.search(rest) and (looks := dated.take(rest)) is not None and {"time", "day"} <= set(looks.got):
        said_calendar = True   # 4.106.0: "add lunch with Jo on Friday at 12"
    with_them = not said_calendar and verb == "book" and not event and _SEEN_BY.match(rest) is not None and (looks := dated.take(rest)) is not None and {"time", "day"} <= set(looks.got)
    if not said_calendar and not with_them and verb != "book in" and not (event and verb not in ("book", "make", "set up")):   # "make an appointment": with them, not just in the calendar
        return None
    if event and not event.group("kept"):
        rest = rest[event.end():].strip()
    span, ends = timedelta(hours=1), None
    if r := _RANGE.search(rest):
        end = _clock_hours(r.group("b"), r.group("bh"))
        half = r.group("ah") or r.group("bh")
        begin = _clock_hours(r.group("a"), half)
        if end is None or begin is None or not half and min(int(re.match(r"\d+", r.group(g)).group(0)) for g in "ab") < 7 < 13:  # type: ignore[union-attr]
            if end is None or begin is None or begin[0] > 6 or end[0] > 6:   # "2 to 4" is the afternoon; "9 to 5" and the rest aren't clear
                return None
            begin, end = (begin[0] + 12, begin[1]), (end[0] + 12, end[1])
        ends = timedelta(hours=end[0] - begin[0], minutes=end[1] - begin[1])
        if ends <= timedelta() and not r.group("ah") and begin[0] >= 12:   # "11 to 1pm"
            begin = (begin[0] - 12, begin[1])
            ends = timedelta(hours=end[0] - begin[0], minutes=end[1] - begin[1])
        if not timedelta() < ends <= timedelta(hours=14):
            return None
        rest = f"{rest[:r.start()].rstrip()} at {begin[0]:02d}:{begin[1]:02d}{rest[r.end():]}".strip()
        span = ends
    elif length := _FOR.search(rest):
        found = jot.length(length.group("len"))
        if found is None or not timedelta(minutes=5) <= found <= timedelta(hours=14):
            return None
        span, rest, ends = found, (rest[:length.start()] + rest[length.end():]).strip(), found
    said = dated.take(rest)
    if said is None or not said.rest or set(said.got) - {"day", "time", "part"} or not set(said.got) & {"day", "time"}:
        return None
    title = _title(said.rest)
    if not title or len(title) > 80 or dated._HANGING.search(title) or dated._LEFT_OVER.search(title):  # noqa: SLF001
        return None
    zone = clock.get_zone(siris.settings.timezone)
    local = now.astimezone(zone)
    days = dated._dates(said.got.get("day"), local)  # noqa: SLF001
    if days is None:
        return None
    plans: list[tuple[str, QuickPlan]] = []
    if "time" not in said.got:
        if "part" in said.got or said.got["day"] == "tonight" or ends is not None or len(days) > 1 and "next" in said.got["day"].split():
            return None   # "tomorrow morning": when?
        day = days[0]
        return QuickPlan("calendar_create_event", {"summary": title, "start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat()},
                         f"Okay, {title} is in your calendar {_day(day, local)}, all day.")
    hours = dated._hours(said.got, False)  # noqa: SLF001
    if hours is None:
        return None
    next_one = "next" in said.got.get("day", "").split() and len(days) > 1
    if next_one and len(hours[0]) > 1:
        return None
    moments = [at for d in (days or [local.date(), local.date() + timedelta(days=1)]) for h in hours[0] if (at := dated._moment(d, h, hours[1], zone)) > now]  # noqa: SLF001
    if not next_one and moments:
        moments = [a for a in moments if a.astimezone(zone).date() == moments[0].astimezone(zone).date()]
    for at in moments:
        there = at.astimezone(zone)
        lasts = "" if ends is None else f", for {jot.spoken(span)}"
        plans.append((f"{there:%A} {there.day} {there:%B}" if next_one else f"{there:%-I:%M %p}".replace(":00", ""), QuickPlan(
            "calendar_create_event", {"summary": title, "start": there.isoformat(), "end": (there + span).isoformat()},
            f"Okay, {title} is in your calendar {_at(at, now, zone)}{lasts}.{_clash(siris, at, at + span)}{' That part is all I can do: book it with them yourself.' if with_them else ''}")))
    if len(plans) == 1:
        return plans[0][1]
    if len(plans) != 2:
        return None
    names = [n.replace("AM", "am").replace("PM", "pm") for n, _ in plans]
    return Question([Option(f"{n} {n.replace(' ', '')} {'' if next_one else 'morning' if n.endswith('am') else 'evening night'} {n[-2:]}", p.tool, p.arguments, p.reply) for n, (_, p) in zip(names, plans, strict=True)],
                    text=f"Do you mean {names[0]} or {names[1]}?")


_FIND = re.compile(rf"^(?:find(?: me)?|make|book(?: in)?|fit in|get me|block out|set aside) (?:some time|time|(?P<len>{jot.LENGTH}|(?:one|two|three|four) hours?))(?: (?P<when>today|tomorrow|this week|next week|(?:on|this) \w+day))?"
                   r"(?: in the (?P<part>morning|afternoon|evening))? (?:for|to) (?P<what>.+?)(?: (?P<when2>today|tomorrow|this week|next week|(?:on|this) \w+day))?(?: in the (?P<part2>morning|afternoon|evening))?$", re.I)
_NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4"}


def gap(siris: "SirisAI", length: str | None, when: str | None, part: str | None, local: datetime) -> dict[str, Any] | None:
    """What to ask calendar_find_free_time for (4.92.0)."""
    from app.planning import week

    span = jot.length(" ".join(_NUMBERS.get(w, w) for w in length.lower().split() if w not in ("free", "spare"))) if length else timedelta(hours=1)
    if span is None or not timedelta(minutes=5) <= span <= timedelta(hours=8):
        return None
    today, when = local.date(), (when or "this week").lower()
    if when == "this week":
        first, last = today, today + timedelta(days=6)
    elif when == "next week":
        first = week.next_week(today)
        last = first + timedelta(days=6)
    else:
        days = dated._dates(re.sub(r"^(?:on|this) ", "", when), local)  # noqa: SLF001
        if not days:
            return None
        first = last = days[0]
    return {"minutes": int(span.total_seconds() // 60), "from_date": first.isoformat(), "to_date": last.isoformat(), **({"part": part.lower()} if part else {})}


def _find(siris: "SirisAI", text: str, now: datetime) -> "Question | QuickPlan | None":
    """"Find an hour this week for the gym": up to three gaps to choose from, and the one you say goes in the calendar."""
    from app.cortex.quick import QuickPlan
    from app.cortex.instant import _unread
    from app.planning import week

    m = _FIND.match(text)
    if m is None or siris.tools.get("calendar_find_free_time") is None or _NOT_EVENTS.search(m.group("what")):
        return None
    zone = clock.get_zone(siris.settings.timezone)
    asked = gap(siris, m.group("len"), m.group("when") or m.group("when2"), m.group("part") or m.group("part2"), now.astimezone(zone))
    title = _title(m.group("what"))
    if asked is None or not title or len(title) > 80 or dated._LEFT_OVER.search(title):  # noqa: SLF001
        return None
    rows = week.free_time(siris, asked["minutes"], date.fromisoformat(asked["from_date"]), date.fromisoformat(asked["to_date"]), asked.get("part"), now)
    local, plans = now.astimezone(zone), []
    for r in rows:
        start, end = datetime.fromisoformat(r["start"]), datetime.fromisoformat(r["end"])
        lasts = "" if m.group("len") is None else f", for {jot.spoken(end - start)}"
        plans.append((f"{_day(start.date(), local) if (start.date() - local.date()).days > 6 or start.date() <= local.date() + timedelta(days=1) else f'on {start:%A}'} at {start:%-I:%M %p}".replace(":00", "").replace("AM", "am").replace("PM", "pm"), f"{start:%A} {start.day} {start:%B} {start:%-I:%M} {start:%p}", QuickPlan(
            "calendar_create_event", {"summary": title, "start": r["start"], "end": r["end"]}, f"Okay, {title} is in your calendar {_at(start, now, zone)}{lasts}.")))
    names = [n for n, _, _ in plans]
    listed = f"{', '.join(names[:-1])} or {names[-1]}" if names else ""
    options = [Option(f"{n} {full}", p.tool, p.arguments, p.reply) for n, full, p in plans]
    if len(options) < 2:   # one or none isn't a choice: the model says so and asks
        return None
    return Question(options, text=f"You're free {listed}. Which one for {title}?{_unread(siris)}")


def _day(day: Any, local: datetime) -> str:
    gap = (day - local.date()).days
    return "today" if gap == 0 else "tomorrow" if gap == 1 else f"on {day:%A} {day.day} {day:%B}"


def _at(at: datetime, now: datetime, zone: Any) -> str:
    text = dated._said_at(at, now, zone)  # noqa: SLF001
    return f"today {text}" if text.startswith("at ") else text


def _clash(siris: "SirisAI", start: datetime, end: datetime) -> str:
    try:
        there = [e for e in siris.calendar.events_between(start, end) if len(str(e.get("start") or "")) > 10]  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 - it's still added
        return " I couldn't check what else is on then."
    names = [str(e.get("summary") or "something else") for e in there][:3]
    return f" That's at the same time as {' and '.join(names)}." if names else ""


def _events(siris: "SirisAI", what: str, now: datetime, conversation_id: str | None) -> list[dict[str, Any]]:
    """The coming events `what` names, on the day it says if it says one."""
    zone = clock.get_zone(siris.settings.timezone)
    ahead = [e for e in siris.calendar.events_between(now, now + SOON) if e.get("start")]  # type: ignore[union-attr]
    from app.cortex import that   # 4.101.0: "move the second one", straight after they were read out

    if (e := that.one(siris, conversation_id, re.sub(r"^my ", "the ", what.strip(), flags=re.I), "event", now=now)) is not None:
        return [x for x in ahead if x.get("summary") == e.get("summary") and _start(x, zone) == _start(e, zone)]
    if _IT.match(what.strip()):
        last = change.last_result(siris, conversation_id, ("calendar_create_event", "calendar_move_event"), now) or {}
        return [e for e in ahead if last.get("start") and e.get("summary") == last.get("summary") and _start(e, zone) == _start(last, zone)]
    said = dated.take(what)
    if said is None or not said.rest or set(said.got) - {"day"}:
        return []
    found = tools.named(ahead, said.rest)
    if "day" in said.got:
        days = dated._dates(said.got["day"], now.astimezone(zone)) or []  # noqa: SLF001
        found = [e for e in found if _start(e, zone).astimezone(zone).date() in days]
    return [e for e in found if _start(e, zone) > now or len(str(e["start"])) == 10]


def _start(e: dict[str, Any], zone: Any) -> datetime:
    at = datetime.fromisoformat(str(e["start"]))
    return at if at.tzinfo else at.replace(tzinfo=zone)


def _which(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One of each name: the soonest, since "my haircut" is the next one."""
    once: dict[str, dict[str, Any]] = {}
    for e in rows:
        once.setdefault(str(e["summary"]).lower(), e)
    return list(once.values())


def _change(siris: "SirisAI", rows: list[dict[str, Any]], step: Any) -> "QuickPlan | Question | None":
    rows = _which(rows)
    if not 1 <= len(rows) <= 4:
        return None
    if len(rows) == 1:
        return step(rows[0])
    options = []
    for e in rows:
        found = step(e)
        if found is None or isinstance(found, Question):
            return None
        options.append(Option(str(e["summary"]), found.tool, found.arguments, found.reply))
    return Question(options, text=f"Did you mean {', '.join(o.label for o in options[:-1])} or {options[-1].label}?")


def _moved(e: dict[str, Any], at: list[datetime], zone: Any) -> "QuickPlan | Question | None":
    from app.cortex.quick import QuickPlan

    all_day = len(str(e["start"])) == 10
    steps = [QuickPlan("calendar_move_event", {"summary": e["summary"], "start": e["start"], "new_start": (a.date() if all_day else a).isoformat()}, None) for a in (x.astimezone(zone) for x in at)]
    if len(steps) == 1:
        return steps[0]
    if len(steps) != 2 or all_day:
        return None
    there = [a.astimezone(zone) for a in at]
    same = there[0].date() == there[1].date()
    names = [(f"{t:%-I:%M %p}" if same else f"{t:%A} {t.day} {t:%B}").replace(":00", "").replace("AM", "am").replace("PM", "pm") for t in there]
    return Question([Option(f"{n} {n.replace(' ', '')} {'morning' if t.hour < 12 else 'evening night'} {t:%p}", s.tool, s.arguments, None) for n, t, s in zip(names, there, steps, strict=True)],
                    text=f"Do you mean {names[0]} or {names[1]}?")


def plan(siris: "SirisAI", text: str, conversation_id: str | None = None, now: datetime | None = None) -> "QuickPlan | Question | None":
    """`text` as app/cortex/spoken.py's `tidy` leaves it."""
    from app.cortex.quick import QuickPlan

    calendar = getattr(siris, "calendar", None)
    if calendar is None or not calendar.writable:
        return None
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    if siris.tools.get("calendar_create_event") is not None and (found := _find(siris, text, now) or _add(siris, text, now)) is not None:
        return found
    plain = _CAL.sub("", text, count=1)
    if _NOT_EVENTS.search(plain) or siris.tools.get("calendar_move_event") is None or later._CONDITION.search(plain):  # noqa: SLF001
        return None
    if m := _DROP.match(plain):
        if not (plain != text or re.match(r"^cancel\b", text, re.I) or re.search(r"\b(?:appointment|meeting|event|booking)\b", text, re.I) or _IT.match(m.group("what"))):
            return None   # "remove milk"
        return _change(siris, _events(siris, m.group("what"), now, conversation_id),
                       lambda e: QuickPlan("calendar_remove_event", {"summary": e["summary"], "start": e["start"]}, None))
    if (m := _BY.match(plain)) and (m.group("way") or m.group("way2")):
        way, span = (m.group("way") or m.group("way2")).lower(), change._span(m.group("span"))  # noqa: SLF001
        if span is None or way == "forward" and not re.match(r"^bring\b", plain, re.I):
            return None
        sign = -1 if way in ("forward", "earlier") else 1

        def shifted(e: dict[str, Any]) -> "QuickPlan | Question | None":
            if len(str(e["start"])) == 10 and span[1]:
                return None
            at = (_start(e, zone).astimezone(zone) + timedelta(days=sign * span[0])).astimezone(UTC) + sign * span[1]
            return _moved(e, [at], zone) if at > now else None
        return _change(siris, _events(siris, m.group("what"), now, conversation_id), shifted)
    # "move lunch with Sam to Friday at 1": the last " to " that leaves a time after it.
    for cut in [m.start() for m in re.finditer(r" (?:to|until|till) ", plain)][::-1]:
        m = re.match(r"^(?:move|change|reschedule|shift|push|bring|make) (?P<what>.+?)(?: (?:back|forward))?$", plain[:cut], re.I)
        to = plain[cut:].strip().split(" ", 1)[1]
        rows = _events(siris, m.group("what"), now, conversation_id) if m else []
        if rows:
            def step(e: dict[str, Any], to: str = to) -> "QuickPlan | Question | None":
                if len(str(e["start"])) == 10:
                    said = dated.take(to)
                    if said is None or said.rest or set(said.got) != {"day"}:
                        return None
                return _moved(e, change._when(to, _start(e, zone).astimezone(UTC), now, zone), zone)  # noqa: SLF001
            return _change(siris, rows, step)
    if m := re.match(r"^(?:no,? |actually,? )?make (?P<what>it|that|this) (?P<to>[\w:.' ]+?)(?: instead)?$", plain, re.I):
        rows = _events(siris, m.group("what"), now, conversation_id)
        return _moved(rows[0], change._when(m.group("to"), _start(rows[0], zone).astimezone(UTC), now, zone), zone) if len(rows) == 1 else None  # noqa: SLF001
    return None


__all__ = ["plan"]
