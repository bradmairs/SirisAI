"""The week ahead, and finding time in it (4.92.0).

"What does my week look like?" puts the next seven days together: what's in the calendar and what overlaps, bills due,
parcels arriving, birthdays, reminders, and the weather when it matters (rain likely, or very hot). On Sunday at
SIRISAI_WEEK_AHEAD_HOUR_LOCAL (5 pm; blank turns it off) the same thing is a card for Monday to Sunday.

"Find an hour this week for the gym" looks for gaps that long, in the hours asked for (9 to 6 unless you say morning,
afternoon or evening), one a day, and offers up to three. Your choice goes in the calendar.

All of it is worked out by code. A part that can't be read is said, not skipped in silence. Amounts are left out: money
stays at home.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

SOURCE = "week"
PARTS = {"morning": (8, 12), "afternoon": (12, 17), "evening": (17, 21), "night": (17, 21)}
DAY = (9, 18)
STEP = timedelta(minutes=30)
WET, HOT = 60, 35   # % chance of rain, degrees


def _midnight(d: date, zone: Any) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=zone)


def _said(at: datetime) -> str:
    return f"{at.hour % 12 or 12}{f':{at.minute:02d}' if at.minute else ''} {'am' if at.hour < 12 else 'pm'}"


def _span(e: dict[str, Any], zone: Any) -> tuple[datetime, datetime, bool] | None:
    """(start, end, all day) of an event, where you live."""
    try:
        start, end = str(e["start"]), str(e.get("end") or e["start"])
        if len(start) == 10:
            first = date.fromisoformat(start)
            return _midnight(first, zone), _midnight(max(date.fromisoformat(end[:10]), first + timedelta(days=1)), zone), True
        a, b = datetime.fromisoformat(start), datetime.fromisoformat(end)
        return a.astimezone(zone), max(a, b).astimezone(zone), False
    except (KeyError, ValueError, TypeError):
        return None


def look(siris: "SirisAI", first: date | None = None, days: int = 7, now: datetime | None = None) -> dict[str, Any]:
    from app.triage.morning import _overlaps
    from app.triage.today import _no_money

    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    today = now.astimezone(zone).date()
    first = first or today
    days = max(1, min(days, 14))
    last = first + timedelta(days=days - 1)
    rows: dict[date, dict[str, Any]] = {
        first + timedelta(days=n): {"date": (first + timedelta(days=n)).isoformat(), "weekday": f"{first + timedelta(days=n):%A}", "events": [], "also": []} for n in range(days)}
    missing: list[str] = []
    clashes: list[str] = []

    def part(name: str, call: Callable[[], None]) -> None:
        try:
            call()
        except Exception:  # noqa: BLE001
            logger.info("The week ahead couldn't read %s", name, exc_info=True)
            missing.append(name)

    def also(on: str | None, text: str) -> None:
        d = date.fromisoformat(str(on)[:10]) if on else None
        if d in rows:
            rows[d]["also"].append(text)

    def events() -> None:
        calendar = getattr(siris, "calendar", None)
        if calendar is None:
            return
        found = calendar.events_between(_midnight(first, zone).astimezone(UTC), _midnight(last + timedelta(days=1), zone).astimezone(UTC))
        missing.extend(getattr(calendar, "unread", None) or [])
        for e in found:
            when = _span(e, zone)
            if when is None:
                continue
            start, end, whole = when
            title = str(e.get("summary") or "something without a title").strip()[:120]
            d = max(start.date(), first)
            if whole:   # on each day it covers
                while d < end.date():
                    if d in rows:
                        rows[d]["events"].append({"summary": title, "all_day": True})
                    d += timedelta(days=1)
            elif d in rows:
                rows[d]["events"].append({"summary": title, "start": start.isoformat(), "end": end.isoformat(), "at": _said(start)})
        clashes.extend(f"{a} and {b}" for a, b in _overlaps(found)[:4])

    def bills() -> None:
        from app.bills import service

        for b in service.upcoming(siris, now=now):
            if b["due_date"] and b["kind"] != "price_rise":
                also(b["due_date"], _no_money(b["label"]))

    def parcels() -> None:
        for p in siris.parcels.active():
            if p.get("eta"):
                also(p["eta"], f"{p['label']} arriving")

    def birthdays() -> None:
        from app.people import service

        for p in service.everyone(siris, now):
            for key, word in (("days_to_birthday", "birthday"), ("days_to_anniversary", "anniversary")):
                if p.get(key) is not None:
                    also((today + timedelta(days=p[key])).isoformat(), f"{p['name']}'s {word}")

    def reminders() -> None:
        from app.reminders import apple

        for r in apple.every(siris):
            at = datetime.fromisoformat(str(r["due_at"]))
            local = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(zone)
            also(local.date().isoformat(), f"reminder at {_said(local)}: {str(r['message'])[:100].rstrip('.')}")

    def weather() -> None:
        tool = siris.tools.get("weather_forecast")
        if tool is None:
            return
        for d in tool.run(days=7):
            words = [w for w in (f"rain likely ({d['rain_chance_percent']}%)" if (d.get("rain_chance_percent") or 0) >= WET else "",
                                 f"{round(d['high_c'])} degrees" if (d.get("high_c") or 0) >= HOT else "") if w]
            if words:
                also(d["date"], " and ".join(words))

    for name, call in (("your calendar", events), ("your bills", bills), ("your parcels", parcels), ("birthdays", birthdays), ("your reminders", reminders), ("the weather", weather)):
        part(name, call)
    for r in rows.values():
        r["events"].sort(key=lambda e: e.get("start") or "")
    timed = {d: sum(1 for e in r["events"] if "start" in e) for d, r in rows.items()}
    busiest = max(timed, key=lambda d: timed[d])
    return {"from": first.isoformat(), "to": last.isoformat(), "days": list(rows.values()), "clashes": clashes,
            "busiest": f"{busiest:%A}" if timed[busiest] >= 3 else None, "could_not_read": list(dict.fromkeys(missing))}


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("\u2019", "").replace("'", "")).strip()


def lines(found: dict[str, Any], today: date) -> list[str]:
    """A line for each day that has something on it."""
    out = []
    for d in found["days"]:
        on = date.fromisoformat(d["date"])
        name = {0: "Today", 1: "Tomorrow"}.get((on - today).days, d["weekday"])
        items = [f"{e['summary']} at {e['at']}" if "at" in e else f"{e['summary']} (all day)" for e in d["events"]]
        whole = {_plain(str(e["summary"])) for e in d["events"]}
        d = {**d, "also": [a for a in d["also"] if _plain(a) not in whole]}   # 4.105.2: a birthday that's in the calendar as well, once
        items = [*items[:6], *([f"{len(items) - 6} more"] if len(items) > 6 else []), *d["also"][:5]]
        if items:
            out.append(f"{name}: {'; '.join(items)}.")
    return out


def spoken(found: dict[str, Any], today: date) -> str:
    from app.cortex.instant import _some

    said = lines(found, today)
    free = [d["weekday"] for d in found["days"] if not any("at" in e for e in d["events"])]
    out = said or ["Nothing on."]
    if found["busiest"]:
        out.append(f"{found['busiest']} is the busiest.")
    if found["clashes"]:
        out.append(f"These overlap: {'; '.join(found['clashes'])}.")
    if said and 0 < len(free) <= 4:
        out.append(f"Nothing booked on {_some(free)}.")
    if found["could_not_read"]:
        out.append(f"I couldn't read {_some(found['could_not_read'])}, so there may be more.")
    return " ".join(out)


def free_time(siris: "SirisAI", minutes: int, first: date, last: date, part: str | None = None, now: datetime | None = None, most: int = 3) -> list[dict[str, str]]:
    """The first gap that long on each day, in the hours asked for; when it's about one day, a few of that day's. Days
    with something all day (a holiday, say) come after the others."""
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    span = timedelta(minutes=max(5, min(int(minutes), 720)))
    opens, closes = PARTS.get(str(part or "").lower(), DAY)
    last = min(last, first + timedelta(days=31))
    calendar = getattr(siris, "calendar", None)
    if calendar is None:
        raise ValueError("No calendar is set up.")
    look_at = getattr(calendar, "events_now", None) or calendar.events_between
    busy = [s for e in look_at(_midnight(first, zone).astimezone(UTC), _midnight(last + timedelta(days=1), zone).astimezone(UTC)) if (s := _span(e, zone))]
    good, later = [], []
    d = first
    while d <= last:
        start, end = datetime(d.year, d.month, d.day, opens, tzinfo=zone), datetime(d.year, d.month, d.day, closes, tzinfo=zone)
        whole = any(s[2] and s[0] <= start < s[1] for s in busy)
        while start + span <= end:
            clash = [s for s in busy if not s[2] and s[0] < start + span and start < s[1]]
            if start > now and not clash:
                (later if whole else good).append({"start": start.isoformat(), "end": (start + span).isoformat(), "said": f"on {start:%A} {start.day} {start:%B} at {_said(start)}"})
                if first != last:
                    break
                start += max(span, timedelta(hours=2)) - STEP
            start += STEP
        d += timedelta(days=1)
    return (good + later)[:most]


def next_week(today: date) -> date:
    return today + timedelta(days=7 - today.weekday())


def weekly(siris: "SirisAI", now: datetime | None = None) -> str:
    """Sunday's card."""
    now = now or datetime.now(UTC)
    today = now.astimezone(clock.get_zone(siris.settings.timezone)).date()
    monday = next_week(today) if today.weekday() > 2 else today - timedelta(days=today.weekday())   # Sunday's, done late, is about this week
    found = look(siris, monday, 7, now)
    body = lines(found, monday - timedelta(days=9))   # by their names: on a card, "tomorrow" is wrong the day after
    if found["clashes"]:
        body.append(f"These overlap: {'; '.join(found['clashes'])}.")
    if found["could_not_read"]:
        body.append(f"I couldn't read {', '.join(found['could_not_read'])}.")
    if not body:
        body = ["Nothing in the calendar, and nothing due."]
    key = f"{SOURCE}:{monday.isoformat()}"
    siris.attention.supersede(SOURCE, key, "A new week")
    siris.attention.raise_item(key, "notice", "The week ahead", source=SOURCE, severity="attention" if found["clashes"] else "info", body="\n".join(body))
    return re.sub(r"\s+", " ", " ".join(body))[:300]
