"""Thin wrapper around the `caldav` library for reading upcoming events.
Works with any CalDAV server -- Nextcloud, Radicale, Baikal, iCloud, a
Google-via-CalDAV bridge, etc.

Unlike the other clients in this tool library, this leans on an existing
library (`caldav`) rather than talking to the protocol directly: CalDAV's
PROPFIND/REPORT XML queries and recurrence expansion are exactly the kind
of thing worth trusting to a maintained library instead of hand-rolling,
the same reasoning that has SQLAlchemy and httpx doing the equivalent jobs
elsewhere in this app. Couldn't be verified against a live CalDAV server in
development -- timezone/recurrence edge cases on a specific server are the
most likely place this needs adjustment.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import caldav
from app.calendar.ics import attendees, ends

logger = logging.getLogger(__name__)

# How long the list of calendars is kept (a new calendar shows within this).
_CALENDARS_SECONDS = 3600.0
TIMEOUT_SECONDS = 20   # NEXT_VERSION: without one, a reply that never came held up every calendar question until a restart


class CalendarClient:
    def __init__(self, url: str, username: str, password: str) -> None:
        self.name = "CalDAV"
        self._dav_client = caldav.DAVClient(
            url=url, username=username, password=password, timeout=TIMEOUT_SECONDS
        )
        self._calendars: tuple[float, list[Any]] | None = None
        self._lock = threading.Lock()

    def _list(self) -> list[Any]:
        """The account's calendars, asked for once an hour: finding them took longer than reading them."""
        with self._lock:
            if self._calendars is None or time.monotonic() - self._calendars[0] > _CALENDARS_SECONDS:
                self._calendars = (time.monotonic(), list(self._dav_client.principal().calendars()))
            return self._calendars[1]

    def upcoming_events(self, days_ahead: int = 7) -> list[dict[str, Any]]:
        start = datetime.now(UTC)
        return self.events_between(start, start + timedelta(days=days_ahead))

    def events_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Every event across all calendars that overlaps [start, end) --
        the same query `upcoming_events` uses for "what's coming up", but
        with an arbitrary window instead of always starting now. Also the
        basis for conflict checking (milestone 63): whatever this returns
        for a proposed new event's own [start, end) is exactly what that
        event would conflict with."""
        calendars = self._list()
        if not calendars:
            return []
        try:
            with ThreadPoolExecutor(max_workers=min(6, len(calendars))) as pool:
                found = list(pool.map(lambda cal: self._read(cal, start, end), calendars))
        except Exception:
            with self._lock:
                self._calendars = None  # a calendar may have been removed: look again next time
            raise
        events = [event for one in found for event in one]
        events.sort(key=lambda e: e["start"] or "")
        return events

    @staticmethod
    def _read(cal: Any, start: datetime, end: datetime) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for event in cal.search(start=start, end=end, event=True, expand=True):
            for component in event.icalendar_instance.walk("VEVENT"):
                if str(component.get("status", "")).upper() == "CANCELLED":
                    continue   # an invitation that was called off stays in the calendar
                dtstart = component.get("dtstart")
                dtend = ends(component)
                location = component.get("location")
                events.append(
                    {
                        "summary": str(component.get("summary", "")),
                        "start": dtstart.dt.isoformat() if dtstart else None,
                        "end": dtend.dt.isoformat() if dtend else None,
                        "location": str(location) if location else None,
                        "calendar": cal.name,
                        "attendees": attendees(component),
                    }
                )
        return events

    def create_event(
        self,
        summary: str,
        start: datetime | date,
        end: datetime | date,
        location: str | None = None,
        calendar_name: str | None = None,
    ) -> dict[str, Any]:
        """Creates a new event on `calendar_name` (or the principal's
        first calendar if not given -- most CalDAV setups this app
        targets have exactly one calendar worth writing to). Does not
        check for conflicts itself -- see CalendarCreateEventTool.dry_run(),
        which reports them upfront via `events_between()` so the model (or
        a human confirming) can decide, rather than this silently
        overwriting nothing (CalDAV events don't collide, they just
        double-book) or silently refusing."""
        principal = self._dav_client.principal()
        calendars = principal.calendars()
        if not calendars:
            raise ValueError("No calendars available to create an event in.")

        # 4.91.0: iCloud lists its reminder lists as calendars too, and an event can't go in one.
        calendar = next((cal for cal in calendars if self._takes_events(cal)), calendars[0]) if len(calendars) > 1 and calendar_name is None else calendars[0]
        if calendar_name is not None:
            matches = [cal for cal in calendars if cal.name == calendar_name]
            if not matches:
                raise ValueError(f"No calendar named '{calendar_name}' found.")
            calendar = matches[0]

        kwargs: dict[str, Any] = {"summary": summary, "dtstart": start, "dtend": end}
        if location is not None:
            kwargs["location"] = location
        calendar.add_event(**kwargs)

        return {
            "summary": summary,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "location": location,
            "calendar": calendar.name,
        }


    @staticmethod
    def _takes_events(cal: Any) -> bool:
        try:
            return "VEVENT" in cal.get_supported_components()
        except Exception:  # noqa: BLE001 - it doesn't say
            return False

    def _the_event(self, summary: str, start: datetime | date) -> tuple[Any, Any]:
        """(the calendar's own object, its VEVENT) for one that doesn't repeat and has nobody else invited."""
        day = start if not isinstance(start, datetime) else None
        first = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(days=1) if day else start - timedelta(minutes=1)  # type: ignore[operator]
        last = first + (timedelta(days=3) if day else timedelta(minutes=2))
        for cal in self._list():
            for event in cal.search(start=first, end=last, event=True, expand=False):
                parts = event.icalendar_instance.walk("VEVENT")
                for c in parts:
                    at = c.get("dtstart").dt if c.get("dtstart") else None
                    if str(c.get("summary", "")) != summary or at is None:
                        continue
                    repeats = c.get("rrule") is not None or c.get("rdate") is not None or c.get("recurrence-id") is not None or len(parts) > 1
                    if not repeats and (at != start if day or not isinstance(at, datetime) else not at.tzinfo or at.astimezone(UTC) != start.astimezone(UTC)):  # type: ignore[union-attr]
                        continue
                    if repeats:
                        raise CantChange(f"{summary} repeats, so change it in your calendar app: I can only change a single event.")
                    if attendees(c):
                        raise CantChange(f"Other people are invited to {summary}, so change it in your calendar app, which will tell them.")
                    return event, c
        raise CantChange(f"I couldn't find {summary} in a calendar I can change.")

    def move_event(self, summary: str, start: datetime | date, new_start: datetime | date) -> dict[str, Any]:
        """The same event, as long as it was, with its place, notes and alerts kept (4.91.0)."""
        event, component = self._the_event(summary, start)
        was, ends = component.get("dtstart").dt, component.get("dtend").dt if component.get("dtend") else None
        if isinstance(was, datetime) != isinstance(new_start, datetime):
            raise CantChange(f"{summary} is {'at a set time' if isinstance(was, datetime) else 'all day'}, so I can't move it to that.")
        if isinstance(was, datetime) and was.tzinfo is not None:
            new_start = new_start.astimezone(was.tzinfo)  # type: ignore[union-attr]
        with event.edit_icalendar_component() as c:
            for key, value in (("dtstart", new_start), ("dtend", new_start + (ends - was) if ends is not None else None)):
                if value is not None:
                    del c[key]
                    c.add(key, value)
        event.save()
        end = new_start + (ends - was) if ends is not None else None
        return {"summary": summary, "start": new_start.isoformat(), "end": end.isoformat() if end else None}

    def delete_event(self, summary: str, start: datetime | date) -> dict[str, Any]:
        event, component = self._the_event(summary, start)
        end, place = component.get("dtend"), component.get("location")
        event.delete()
        return {"summary": summary, "start": start.isoformat(), "end": end.dt.isoformat() if end else None, "location": str(place) if place else None}


class CantChange(ValueError):
    """Said to the person as it is (4.91.0)."""


class _Source(Protocol):
    name: str

    def events_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]: ...


class CalendarSet:
    """Every calendar SirisAI reads, as one: a CalDAV account (iCloud,
    Nextcloud...) plus any number of read-only .ics feeds (Google Calendar's
    secret address, see app/calendar/ics.py). Calendars named in `exclude`
    are left out everywhere. A source that fails is skipped and logged, so a
    dead feed never hides the others; only if every source fails does the
    call raise.

    New events go to the CalDAV account; feeds are read-only."""

    def __init__(
        self,
        caldav_client: CalendarClient | None = None,
        feeds: list[_Source] | None = None,
        exclude: str = "",
        timezone: str = "UTC",
    ) -> None:
        self._caldav = caldav_client
        self._sources: list[_Source] = ([caldav_client] if caldav_client else []) + list(feeds or [])
        self._exclude = {e.strip().lower() for e in exclude.split(",") if e.strip()}
        self._zone = ZoneInfo(timezone)
        self.unread: list[str] = []   # 4.91.0: the calendars the last look couldn't read, so "nothing on" isn't said as if it had

    @property
    def writable(self) -> bool:
        return self._caldav is not None

    def upcoming_events(self, days_ahead: int = 7) -> list[dict[str, Any]]:
        start = datetime.now(UTC)
        return self.events_between(start, start + timedelta(days=days_ahead))

    def events_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return self._between(self._sources, start, end)

    def events_now(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Straight from the calendars, not the remembered answer: for a clash check, or that an event was saved."""
        return self._between([getattr(s, "live", s) for s in self._sources], start, end)

    def warm(self) -> None:
        for source in self._sources:
            if hasattr(source, "refresh"):
                try:
                    source.refresh()
                except Exception as exc:  # noqa: BLE001 - tried again in a few minutes
                    logger.warning("Calendar %s couldn't be read ahead: %s", source.name, exc)

    def _between(self, sources: list[Any], start: datetime, end: datetime) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        errors: list[Exception] = []
        unread: list[str] = []
        for source in sources:
            try:
                events += source.events_between(start, end)
            except Exception as exc:  # one dead calendar never hides the rest
                logger.warning("Calendar %s unavailable: %s", source.name, exc)
                errors.append(exc)
                unread.append("your main calendar" if source.name == "CalDAV" else source.name if "calendar" in source.name.lower() else f"the {source.name} calendar")
        self.unread = unread
        if errors and len(errors) == len(sources):
            raise errors[0]
        events = [self._localise(e) for e in events if str(e.get("calendar") or "").strip().lower() not in self._exclude]
        events.sort(key=self._sort_key)
        return events

    def _localise(self, event: dict[str, Any]) -> dict[str, Any]:
        """Times in SIRISAI_TIMEZONE whatever zone the calendar stored them
        in, so "is it tomorrow?" is a plain date comparison everywhere."""
        out = dict(event)
        for key in ("start", "end"):
            value = out.get(key)
            if isinstance(value, str) and len(value) > 10:
                try:
                    moment = datetime.fromisoformat(value)
                except ValueError:
                    continue
                out[key] = (moment if moment.tzinfo else moment.replace(tzinfo=self._zone)).astimezone(self._zone).isoformat()
        return out

    def _sort_key(self, event: dict[str, Any]) -> datetime:
        """Chronological across sources: all-day dates sort at local
        midnight, and offsets (+10:00 vs Z) are compared as instants, not text."""
        value = event.get("start")
        try:
            if isinstance(value, str) and len(value) <= 10:
                d = date.fromisoformat(value)
                return datetime(d.year, d.month, d.day, tzinfo=self._zone)
            moment = datetime.fromisoformat(str(value))
            return moment if moment.tzinfo else moment.replace(tzinfo=self._zone)
        except ValueError:
            return datetime.max.replace(tzinfo=UTC)

    def create_event(
        self,
        summary: str,
        start: datetime | date,
        end: datetime | date,
        location: str | None = None,
        calendar_name: str | None = None,
    ) -> dict[str, Any]:
        if self._caldav is None:
            raise ValueError(
                "Your calendars are connected read-only (calendar feeds). "
                "Set SIRISAI_CALDAV_URL (e.g. iCloud) to add events."
            )
        return self._caldav.create_event(summary, start, end, location=location, calendar_name=calendar_name)

    def move_event(self, summary: str, start: datetime | date, new_start: datetime | date) -> dict[str, Any]:
        return self._own().move_event(summary, start, new_start)

    def delete_event(self, summary: str, start: datetime | date) -> dict[str, Any]:
        return self._own().delete_event(summary, start)

    def _own(self) -> Any:
        if self._caldav is None:
            raise CantChange("Your calendars are connected to read only, so I can't change them. SIRISAI_CALDAV_URL (iCloud, say) lets me.")
        return self._caldav

    def moment(self, text: str) -> datetime | date:
        """A date for all day, or a time where you live."""
        if len(text.strip()) == 10:
            return date.fromisoformat(text.strip())
        at = datetime.fromisoformat(text.strip())
        return at if at.tzinfo else at.replace(tzinfo=self._zone)

    def bounds(self, start: str, end: str) -> tuple[datetime, datetime]:
        """What to look between: midnight to midnight where you live, for all day."""
        def at(text: str) -> datetime:
            m = self.moment(text)
            return m if isinstance(m, datetime) else datetime(m.year, m.month, m.day, tzinfo=self._zone)
        return at(start), at(end)
