"""Your tasks, and the shape of your week, without the model (4.108.0).

"What's overdue?", "what's my next task?", "how many tasks do I have?", "what's due this week?" from SirisOS's list, which
is Apple Reminders; "what meetings do I have this week?", "who am I meeting?", "how much free time do I have today?" from
the calendar. app/cortex/tasks.py adds, ticks off and moves tasks.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from app.cortex.instant import Instant, _at, _clock, _count, _day, _join, _Miss, _now, _rows, _rx, _some, _unread
from app.cortex.mine import _asks

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_TASKS = r"(?:tasks?|to-?dos?|to do(?: list)?|jobs? to do|things to do|reminders list)"
_LATE = _rx(rf"what(?:'s| is| am i| are)(?: my)? overdue(?: {_TASKS})?|(?:what|which) {_TASKS} (?:are|is) (?:overdue|late)|(?:do i have|is|are)(?: there)? any(?:thing| {_TASKS})? overdue(?: {_TASKS})?|what am i (?:late|behind) (?:on|with)|how many {_TASKS} are (?:overdue|late)")
_NEXT = _rx(rf"what(?:'s| is) (?:my |the )?(?:next|first|top) (?:task|to-?do|job|thing to do|thing on my (?:list|to-?do list))|what should i (?:(?:do|work on|start with) (?:first|next)|start with|work on)(?: today)?|what(?:'s| is) next on my (?:list|to-?do list)")
_MANY = _rx(rf"how many (?:open |outstanding )?{_TASKS} (?:do i have|have i got|are (?:there|left)|are on my list)(?: (?:left|open|due))?(?: (?P<when>today|this week))?|(?:what(?:'s| is| are)|show me|read(?: me)?|list) (?:on )?my (?:tasks|to-?dos?|to-?do list|to do list)(?: (?P<when2>today|this week))?|what {_TASKS} do i have(?: (?P<when3>today|this week))?")
_DUE = _rx(rf"what(?:'s| is| do i have)(?: {_TASKS})? due (?P<when>today|tomorrow|this week|in the next (?:week|few days))|what {_TASKS} are due (?P<when2>today|tomorrow|this week)")
_TICK = _rx(rf"(?:mark|tick|check)(?: off)? (?:the )?(?P<what>.+?)(?: task)? (?:as )?(?:done|off|complete(?:d)?|finished)(?: (?:(?:on|from) )?my (?:tasks|list|to-?do list))?|(?:move|push|postpone) (?:the |my )?(?P<what2>.+?) task (?:to|until|till|back to) .+")


def _open(found: Any, *groups: str) -> list[dict[str, Any]]:
    if not isinstance(found, dict) or not isinstance(found.get("overdue"), list):
        raise _Miss   # an older SirisOS, or it isn't answering
    return [r for g in groups for r in found.get(g) or [] if r.get("title")]


def _title(r: dict[str, Any], today: date, when: bool = True) -> str:
    text = str(r["title"]).strip().rstrip(".")
    if not when or not r.get("due"):
        return text
    on = date.fromisoformat(str(r["due"])[:10])
    late = (today - on).days
    said = f"{_count(late, 'day')} late" if late > 0 else "" if late == 0 else _day(on, today).removeprefix("on ")
    clock = _clock(datetime.combine(on, time.fromisoformat(r["time"]))) if r.get("time") and late <= 0 else ""
    tail = f"{said} at {clock}" if said and clock else said or (f"at {clock}" if clock else "")
    return f"{text} ({tail})" if tail else text


def _hidden(found: Any) -> str:
    n = int(found.get("hidden_work") or 0)
    weekend = not found.get("date") or date.fromisoformat(str(found["date"])[:10]).weekday() > 4   # else it's your time off
    return f" {_count(n, 'work task')} left out {'for the weekend' if weekend else 'while you are off'}." if n else ""


def _facts() -> tuple[str, dict[str, Any]]:
    return "sirisos_facts", {"topic": "tasks"}


def _late(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        late = _open(found, "overdue")
        today = _now(siris).date()
        return (f"{_count(len(late), 'task')} overdue: {_some([_title(r, today) for r in late], 6)}." if late else "Nothing's overdue.") + _hidden(found)

    return Instant([_facts()], say)


def _next(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        now, today = f"{_now(siris):%H:%M}", _now(siris).date()
        todays = _open(found, "today")
        timed = sorted((r for r in todays if r.get("time")), key=lambda r: r["time"])
        soon = [r for r in timed if now <= r["time"]][:1]
        late = _open(found, "overdue")
        first = soon if soon and int(soon[0]["time"][:2]) * 60 + int(soon[0]["time"][3:]) - _now(siris).hour * 60 - _now(siris).minute <= 60 else late[:1] or [r for r in timed if r["time"] < now][:1] or soon or todays[:1] or _open(found, "week")[:1]
        if not first:
            return "Nothing on your list for the next week." + _hidden(found)
        rest = [r for r in [*late, *todays] if r is not first[0]]
        return f"{_title(first[0], today)}." + (f" After that: {_some([_title(r, today) for r in rest], 3)}." if rest else "") + _hidden(found)

    return Instant([_facts()], say)


def _many(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None
    when = (m.group("when") or m.group("when2") or m.group("when3") or "this week").lower()

    def say(found: Any) -> str:
        today = _now(siris).date()
        late, todays, week = (_open(found, g) for g in ("overdue", "today", "week"))
        every = [*late, *todays, *([] if when == "today" else week)]
        if not every:
            return f"No tasks {when}." + _hidden(found)
        parts = [f"{len(late)} overdue" if late else "", f"{len(todays)} due today" if todays else "", f"{len(week)} later this week" if week and when != "today" else ""]
        return f"{_count(len(every), 'task')} with a date: {_join([p for p in parts if p])}. {_some([_title(r, today) for r in every], 6)}.{_hidden(found)}"

    return Instant([_facts()], say)


def _due(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Tasks and bills together: "due" is said of both."""
    when = (m.group("when") or m.group("when2")).lower()
    calls = [_facts()] if _asks(siris, "sirisos_facts") else []
    only_tasks = re.search(rf"\b{_TASKS} (?:are )?due", m.group(0), re.I) is not None
    if _asks(siris, "bills_upcoming") and not only_tasks:
        calls.append(("bills_upcoming", {}))
    if not calls or calls[0][0] != "sirisos_facts":
        return None

    def say(found: Any, bills: Any = None) -> str:
        today = _now(siris).date()
        tomorrow, last = today + timedelta(days=1), today + timedelta(days=6)
        rows: list[dict[str, Any]] = []
        try:
            rows = _open(found, "today", "week") if when != "today" else _open(found, "today")
            known = True
        except _Miss:
            known = False
        if when == "tomorrow":
            rows = [r for r in rows if r.get("due") == tomorrow.isoformat()]
        span = {"today": (today, today), "tomorrow": (tomorrow, tomorrow)}.get(when, (today, last))
        owed = [str(b.get("label") or b.get("service")) for b in (bills if isinstance(bills, list) else []) if span[0].isoformat() <= str(b.get("due_date") or "") <= span[1].isoformat()]
        if not known and bills is None:
            raise _Miss
        parts = [f"{_some([_title(r, today, when == 'this week' or when.startswith('in ') or bool(r.get('time'))) for r in rows], 8)}." if rows else "", f"Bills: {_some(owed, 4)}." if owed else ""]
        text = " ".join(p for p in parts if p) or f"Nothing's due {when}."
        return text + ("" if known else " I couldn't read your tasks.") + (_hidden(found) if known else "")

    return Instant(calls, say, optional=True)


def _cant(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    """Ticking off or moving a task that isn't there: app/cortex/tasks.py does it when one is."""
    if not _asks(siris, "sirisos_facts"):
        return None
    what = (m.group("what") or m.group("what2")).strip()
    if not re.search(rf"\b{_TASKS}\b|\blist\b|\btask\b", m.group(0), re.I) or re.search(r"\b(?:shopping|grocery)\b", m.group(0), re.I) or [r for r in siris.reminders.list_pending() if _alike(what, str(r["message"]))]:
        return None

    def say(found: Any) -> str:
        every = _open(found, "overdue", "today", "week", "later", "someday")
        if [r for r in every if _alike(what, str(r["title"]))]:
            raise _Miss   # it's there, so something else was wrong
        near = [r for r in every if {w for w in re.findall(r"\w{4,}", what.lower())} & set(re.findall(r"\w{4,}", str(r["title"]).lower()))]
        return f"I can't find \"{what}\" on your list." + (f" The nearest is \"{near[0]['title']}\"." if near else "")

    return Instant([_facts()], say)


def _alike(said: str, title: str) -> bool:
    a, b = ({w for w in re.findall(r"\w+", t.lower())} - {"the", "a", "an", "my", "to"} for t in (said, title))
    return bool(a) and a <= b


# ---- meetings ----

_W = r"(?P<{0}>today|tomorrow|this week|next week|this (?:morning|afternoon)|(?:on )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
_MEET = r"(?:meetings?|appointments?|calls)"
_MEETINGS = _rx(rf"what {_MEET} (?:do i have|have i got|are (?:there|on))(?: on)? {_W.format('when')}|(?:do i have|have i got|are there) any {_MEET} {_W.format('when2')}|how many {_MEET} (?:do i have|have i got|are there) {_W.format('when3')}|how (?:busy|full) (?:am i|is my (?:day|week|calendar)) {_W.format('when4')}|how many hours of {_MEET} (?:do i have|have i got) {_W.format('when5')}")
_WHO = _rx(rf"who (?:am i|are we) (?:meeting|seeing|meeting with)(?: with)? {_W.format('when')}|who do i (?:have (?:a )?meetings?|meet) with {_W.format('when2')}")
_FREE = _rx(rf"how much (?:free|spare) time (?:do i have|have i got|is there)(?: left)? {_W.format('when')}|(?:how much|when) (?:of )?(?:my )?(?:day )?(?:is|am i) free {_W.format('when2')}")
WORK = (time(9), time(17, 30))


def _span(siris: "SirisAI", when: str) -> tuple[date, date, str]:
    today, w = _now(siris).date(), when.lower().removeprefix("on ")
    monday = today - timedelta(days=today.weekday())
    if w.startswith(("today", "this m", "this a")):
        return today, today, w
    if w == "tomorrow":
        return today + timedelta(days=1), today + timedelta(days=1), w
    if w == "this week":
        return today, monday + timedelta(days=6), w
    if w == "next week":
        return monday + timedelta(days=7), monday + timedelta(days=13), w
    ahead = (["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"].index(w) - today.weekday()) % 7
    return today + timedelta(days=ahead), today + timedelta(days=ahead), f"on {w.title()}" if ahead else "today"


def _events(siris: "SirisAI", found: Any, first: date, last: date, part: str) -> list[tuple[datetime, datetime, str, list[str]]]:
    out = []
    for e in _rows(found):
        if not e.get("start"):
            continue
        on, at = _at(siris, str(e["start"]))
        if at is None or not first <= on <= last:
            continue   # all day: a holiday, not a meeting
        _, end = _at(siris, str(e.get("end") or e["start"]))
        zone = _now(siris).tzinfo
        at, end = (x if x is None or x.tzinfo else x.replace(tzinfo=zone) for x in (at, end))
        assert at is not None
        if "morning" in part and at.hour >= 12 or "afternoon" in part and not 12 <= at.hour < 18:
            continue
        out.append((at, end or at, str(e.get("summary") or "something without a title").strip(), [str(a) for a in e.get("attendees") or []]))
    return sorted(out, key=lambda e: e[0])


def _calls(siris: "SirisAI", last: date) -> list[tuple[str, dict[str, Any]]]:
    return [("calendar_upcoming_events", {"days_ahead": max(1, min(14, (last - _now(siris).date()).days + 1))})]


def _picked(m: re.Match[str]) -> str:
    return next(v for k, v in m.groupdict().items() if k.startswith("when") and v)


def _length(minutes: float) -> str:
    h, mins = divmod(round(minutes), 60)
    return f"{_count(h, 'hour')}{f' {mins} min' if mins else ''}" if h else f"{mins} min"


def _meetings(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "calendar_upcoming_events"):
        return None
    first, last, label = _span(siris, _picked(m))

    def say(found: Any) -> str:
        events, today = _events(siris, found, first, last, label), _now(siris).date()
        if not events:
            return f"Nothing with a time in your calendar {label}.{_unread(siris)}"
        total = _busy(events)
        listed = [f"{title} {'' if first == last else _day(at.date(), today) + ' '}at {_clock(at)}" for at, _, title, _ in events]
        lead = f"{_count(len(events), 'thing')} {label}, {_length(total)} in all: " if len(events) > 1 else ""
        return f"{lead}{_some(listed, 7)}.{_unread(siris)}"

    return Instant(_calls(siris, last), say)


def _busy(events: list[tuple[datetime, datetime, str, list[str]]]) -> float:
    """Minutes, with two at once counted once."""
    total, until = 0.0, None
    for at, end, _, _ in events:
        start = max(at, until) if until else at
        if end > start:
            total += (end - start).total_seconds() / 60
            until = end
    return total


def _who(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "calendar_upcoming_events"):
        return None
    first, last, label = _span(siris, _picked(m))

    def say(found: Any) -> str:
        events, today = _events(siris, found, first, last, label), _now(siris).date()
        if not events:
            return f"Nobody that I can see: there's nothing with a time in your calendar {label}.{_unread(siris)}"
        said = []
        for at, _, title, people in events:
            names = [re.sub(r"\s*<[^>]*>$", "", p).split("@")[0].strip() for p in people]
            day = "" if first == last else f" {_day(at.date(), today)}"
            said.append(f"{_some([n for n in names if n], 4)}{day} at {_clock(at)} ({title})" if any(names) else f"{title}{day} at {_clock(at)}")
        return f"{'; '.join(said[:6])}{f'; and {len(said) - 6} more' if len(said) > 6 else ''}.{_unread(siris)}"

    return Instant(_calls(siris, last), say)


def _free(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "calendar_upcoming_events"):
        return None
    first, last, label = _span(siris, _picked(m))
    if first != last:
        return None
    now = _now(siris)

    def say(found: Any) -> str:
        zone = now.tzinfo
        start, end = (datetime.combine(first, t, zone) for t in WORK)
        if first == now.date():
            if now >= end:
                return "The working day's over, so the evening's yours." + _unread(siris)
            start = max(start, now)
        gaps, at = [], start
        for a, b, _, _ in _events(siris, found, first, last, label):
            if min(a, end) - at >= timedelta(minutes=15):
                gaps.append((at, min(a, end)))
            at = max(at, b)
        if end - at >= timedelta(minutes=15):
            gaps.append((at, end))
        if not gaps:
            return f"None {label}: it's meetings all the way to {_clock(end)}.{_unread(siris)}"
        total = sum((b - a).total_seconds() / 60 for a, b in gaps)
        longest = max(gaps, key=lambda g: g[1] - g[0])
        return f"{_length(total)} {label}{' from now' if first == now.date() and now > datetime.combine(first, WORK[0], zone) else ''} until {_clock(end)}" + (f". The longest stretch is {_clock(longest[0])} to {_clock(longest[1])}" if len(gaps) > 1 else "") + f".{_unread(siris)}"

    return Instant(_calls(siris, last), say)


# ---- pay day ----

_PAID = _rx(r"when (?:do|will|am) (?:i|we) (?:next )?(?:get(?:ting)? paid|paid)(?: next)?|when(?:'s| is) (?:my |the )?(?:next )?pay ?day|how long (?:until|till) (?:pay ?day|i get paid)")


def _paid(siris: "SirisAI", m: re.Match[str]) -> Instant | None:
    if not _asks(siris, "sirisos_facts"):
        return None

    def say(found: Any) -> str:
        nxt = str(((found.get("cashflow") if isinstance(found, dict) else None) or {}).get("next_pay") or "")
        if not re.match(r"\d{4}-\d\d-\d\d", nxt):
            raise _Miss
        on, today = date.fromisoformat(nxt[:10]), _now(siris).date()
        days = (on - today).days
        return f"{on:%A %-d %B}" + (f", in {_count(days, 'day')}." if days > 1 else ", tomorrow." if days == 1 else ", today." if days == 0 else ".")

    return Instant([("sirisos_facts", {"topic": "budget"})], say)


_CLASH = _rx(r"(?:does|do|is|are|have i got|do i have|will)(?: there)? (?:any(?:thing|one)?|my|any of my|the)?(?: (?:events?|meetings?|appointments?|calendar))?(?: (?:on|in) (?:the|my) calendar)?(?: that)? ?(?:clash(?:es|ing)?|overlap(?:s|ping)?|double[- ]booked)(?: (?:on|in) (?:the|my) calendar)?(?: (?P<when>this week|next week))?"
             r"|am i double[- ]booked(?: (?P<when2>this week|next week))?")


def _clashes(siris: "SirisAI", m: re.Match[str]) -> Instant:
    """NEXT_VERSION: "does anything clash this week?"."""
    after = (m.group("when") or m.group("when2") or "").lower() == "next week"

    def say(found: Any) -> str:
        if not isinstance(found, dict) or "clashes" not in found:
            raise _Miss
        rows, when = found["clashes"], "next week" if after else "in the next seven days"
        unread = " I couldn't read all your calendars, though." if any("alendar" in str(x) or x == "the calendar" for x in found.get("could_not_read") or []) else ""
        return f"Yes, {when}: {'; '.join(rows)}.{unread}" if rows else f"No, nothing overlaps {when}.{unread}"

    return Instant([("week_ahead", {"next_week": True} if after else {})], say)


SHAPES = [("overdue", _LATE, _late), ("next task", _NEXT, _next), ("tasks", _MANY, _many), ("due", _DUE, _due), ("cant tick", _TICK, _cant),
          ("meetings", _MEETINGS, _meetings), ("who meeting", _WHO, _who), ("free time", _FREE, _free), ("clashes", _CLASH, _clashes), ("pay day", _PAID, _paid)]

__all__ = ["SHAPES"]
