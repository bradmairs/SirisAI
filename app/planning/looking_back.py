"""How a day or a week went (NEXT_VERSION).

"How was my day?", "how did last week go?": what was in the calendar, what you ticked off, workouts and walks, steps,
sleep and spending, and for a week how each compares with the week before. A week so far is set against the same days of
the last one, so a Wednesday isn't compared with a whole week. SirisOS keeps the tasks, workouts and spending; steps and
sleep are SirisAI's own; the calendar is yours. A part that couldn't be read is named.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from statistics import mean
from typing import TYPE_CHECKING, Any

from app.core import clock

if TYPE_CHECKING:
    from app.core.siris import SirisAI

logger = logging.getLogger(__name__)

PERIODS = ("today", "yesterday", "this-week", "last-week")


def spans(period: str, today: date) -> tuple[date, date, date, date]:
    """(first, last) of the period and of what it's set against."""
    if period == "today":
        return today, today, today - timedelta(days=1), today - timedelta(days=1)
    if period == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=2)
    monday = today - timedelta(days=today.weekday())
    if period == "last-week":
        return monday - timedelta(days=7), monday - timedelta(days=1), monday - timedelta(days=14), monday - timedelta(days=8)
    if period == "this-week":
        return monday, today, monday - timedelta(days=7), today - timedelta(days=7)
    raise ValueError(f"period must be one of {', '.join(PERIODS)}.")


def _kept(events: list[dict[str, Any]]) -> dict[str, Any]:
    of = lambda kind: [e for e in events if e.get("kind") == kind]   # noqa: E731
    title = lambda e: str(e.get("title") or "").strip()   # noqa: E731
    return {"done": [title(e) for e in of("task")], "workouts": [title(e) for e in of("workout")], "walks": [title(e) for e in of("walk")]}


def _body(siris: "SirisAI", first: date, last: date, today: date, a_day: bool) -> dict[str, Any]:
    """Steps and sleep a day. Today's steps aren't finished, so they're left out of a week."""
    from app.health import overview

    data = overview.days(siris, last, (last - first).days)
    rows = {d: v for d, v in data.items() if first.isoformat() <= d <= last.isoformat()}
    steps = [v["steps"] for d, v in rows.items() if v.get("steps") and (a_day or d != today.isoformat())]
    sleep = [v["sleep_hours"] for v in rows.values() if v.get("sleep_hours")]
    return {"steps": round(mean(steps)) if steps else None, "sleep_hours": round(mean(sleep), 2) if sleep else None}


def look(siris: "SirisAI", period: str, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    today = now.astimezone(zone).date()
    first, last, was_first, was_last = spans(period, today)
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    out: dict[str, Any] = {"period": period, "from": first.isoformat(), "to": last.isoformat(), "before": {}, "couldnt_check": []}

    def part(name: str, read: Any) -> None:
        try:
            read()
        except Exception:  # noqa: BLE001 - the rest is still worth having
            logger.info("Looking back couldn't read %s", name, exc_info=True)
            out["couldnt_check"].append(name)

    facts = siris.tools.get("sirisos_facts")
    if facts is not None and "sirisos_facts" not in hidden:
        def kept() -> None:
            for into, a, b in ((out, first, last), (out["before"], was_first, was_last)):
                events = facts.run(topic="day", start=a.isoformat(), end=b.isoformat())["events"]
                into.update(_kept(events))

        def money() -> None:
            for into, a, b in ((out, first, last), (out["before"], was_first, was_last)):
                found = facts.run(topic="spending", start=a.isoformat(), end=b.isoformat())
                # The bank's list can be days behind: spending it hasn't reached isn't "nothing".
                if found.get("data_until") and str(found["data_until"]) >= b.isoformat():
                    into["spent"] = found["spent"]

        part("SirisOS", kept)
        if "SirisOS" not in out["couldnt_check"]:
            part("your spending", money)
    if siris.tools.get("health_summary") is not None and "health_summary" not in hidden:
        a_day = period in ("today", "yesterday")

        def body() -> None:
            out.update(_body(siris, first, last, today, a_day))
            out["before"].update(_body(siris, was_first, was_last, today, a_day))

        part("your steps and sleep", body)
    if siris.calendar is not None and siris.tools.get("calendar_upcoming_events") is not None and "calendar_upcoming_events" not in hidden:
        def events() -> None:
            begin = datetime.combine(first, datetime.min.time(), zone).astimezone(UTC)
            end = min(now, datetime.combine(last + timedelta(days=1), datetime.min.time(), zone).astimezone(UTC))
            rows = siris.calendar.events_between(begin, end)   # type: ignore[union-attr]
            out["events"] = [str(e.get("summary") or "something without a title").strip() for e in sorted(rows, key=lambda e: str(e.get("start") or ""))
                             if "T" in str(e.get("start") or "")]

        part("your calendar", events)
    return out


__all__ = ["PERIODS", "look", "spans"]
