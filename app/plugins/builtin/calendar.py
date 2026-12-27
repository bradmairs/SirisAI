"""Calendar tools over every connected calendar (app/calendar/client.py
CalendarSet): a CalDAV account such as iCloud (SIRISAI_CALDAV_URL) and
read-only .ics feeds such as Google Calendar's secret address
(SIRISAI_CALENDAR_ICS_URLS). Registered when either is set.
"""

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.calendar.client import CalendarSet, CantChange
from app.plugins.base import Tool, ToolPermission, ToolVerification

_TIME_PARAMETER = {
    "type": "string",
    "description": "ISO 8601 date-time, e.g. 2026-09-10T14:00:00Z or 2026-09-10T14:00:00+10:00.",
}


def _live(client: Any) -> Any:
    """Ask the calendar itself, not the remembered answer (app/calendar/remember.py)."""
    return client.events_now if isinstance(client, CalendarSet) else client.events_between


def _moment(client: Any, text: str) -> Any:
    """A date-time, or a date for an event that lasts all day (NEXT_VERSION)."""
    return client.moment(text) if isinstance(client, CalendarSet) else date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text)


def _bounds(client: Any, start: str, end: str) -> tuple[datetime, datetime]:
    return client.bounds(start, end) if isinstance(client, CalendarSet) else (datetime.fromisoformat(start), datetime.fromisoformat(end))


class CalendarUpcomingEventsTool(Tool):
    name = "calendar_upcoming_events"
    description = "List upcoming calendar events across all calendars, soonest first."
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "days_ahead": {
                "type": "integer",
                "description": "How many days ahead to look. Defaults to 7.",
            },
        },
        "required": [],
    }

    def __init__(self, client: CalendarSet) -> None:
        self._client = client

    def run(self, days_ahead: int = 7, **kwargs: Any) -> Any:
        return self._client.upcoming_events(days_ahead=days_ahead)


class CalendarCheckConflictsTool(Tool):
    name = "calendar_check_conflicts"
    description = (
        "List any existing events across all calendars that overlap a given time window -- "
        'for answering "am I free then" or checking before proposing a new event.'
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {"start": _TIME_PARAMETER, "end": _TIME_PARAMETER},
        "required": ["start", "end"],
    }

    def __init__(self, client: CalendarSet) -> None:
        self._client = client

    def run(self, start: str = "", end: str = "", **kwargs: Any) -> Any:
        return _live(self._client)(
            datetime.fromisoformat(start), datetime.fromisoformat(end)
        )


class CalendarCreateEventTool(Tool):
    name = "calendar_create_event"
    description = (
        "Create a new calendar event. Does not refuse or block on an overlapping existing "
        "event -- call dry_run first (or calendar_check_conflicts) to see conflicts before "
        "deciding whether to still go ahead."
    )
    # Reversible (the event can be edited/deleted afterwards) and routine,
    # same "known, undoable action" reasoning as DockerRestartContainerTool
    # -- not CONFIRM_REQUIRED, since dry_run already surfaces the one thing
    # (a conflict) worth pausing over, without a required human-in-the-loop
    # round trip for every event.
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "Event title."},
            "start": {**_TIME_PARAMETER, "description": f"{_TIME_PARAMETER['description']} For all day, just the dates (end is the day after)."},
            "end": _TIME_PARAMETER,
            "location": {"type": "string", "description": "Optional event location."},
            "calendar_name": {
                "type": "string",
                "description": "Which calendar to create it on. Defaults to the first available calendar.",
            },
        },
        "required": ["summary", "start", "end"],
    }

    def __init__(self, client: CalendarSet) -> None:
        self._client = client

    def run(
        self,
        summary: str = "",
        start: str = "",
        end: str = "",
        location: str | None = None,
        calendar_name: str | None = None,
        **kwargs: Any,
    ) -> Any:
        return self._client.create_event(
            summary,
            _moment(self._client, start),
            _moment(self._client, end),
            location=location,
            calendar_name=calendar_name,
        )

    def dry_run(
        self,
        summary: str = "",
        start: str = "",
        end: str = "",
        location: str | None = None,
        calendar_name: str | None = None,
        **kwargs: Any,
    ) -> Any:
        start_dt, end_dt = _bounds(self._client, start, end)
        conflicts = _live(self._client)(start_dt, end_dt)
        return {
            "would_create": {
                "summary": summary,
                "start": start_dt.isoformat(),
                "end": end_dt.isoformat(),
                "location": location,
                "calendar": calendar_name,
            },
            "conflicts": conflicts,
        }

    def verify(self, arguments: dict[str, Any], result: Any) -> ToolVerification:
        """Independent check that the event actually exists on the
        calendar afterwards, not just that caldav's `add_event()` call
        didn't raise -- the same "success doesn't mean it actually
        happened" gap `DockerRestartContainerTool.verify()` (milestone 38)
        and `HomeAssistantCallServiceTool.verify()` (65) close elsewhere.
        A CalDAV PUT can return success without the server actually
        persisting something `events_between()` finds again (a UID
        collision silently dropped, a calendar that rejects an unknown
        property)."""
        summary = arguments.get("summary", "")
        start_dt, end_dt = _bounds(self._client, arguments.get("start", ""), arguments.get("end", ""))
        events = _live(self._client)(start_dt, end_dt)
        if any(e["summary"] == summary for e in events):
            return ToolVerification(
                verified=True,
                detail=f"'{summary}' now appears on the calendar in that window.",
            )
        return ToolVerification(
            verified=False,
            detail=f"'{summary}' does not appear on the calendar after creation.",
        )


_GENERIC = frozenset("my the a an our appointment appointments meeting meetings event events booking calendar with at for".split())
LOOK_AHEAD_DAYS = 365


def named(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The events whose title has every word of `name` that says which one; [] when none of them does."""
    words = {re.sub(r"'s$", "", w) for w in re.findall(r"[\w']+", name.lower())} - _GENERIC
    if not words:
        return []
    return [e for e in events if words <= {re.sub(r"'s$", "", w) for w in re.findall(r"[\w']+", str(e.get("summary") or "").lower())}]


class CalendarFindEventTool(Tool):
    name = "calendar_find_event"
    description = "Find coming events by name, soonest first: 'when is my dentist appointment?'. Looks a year ahead. For what's on a day use calendar_upcoming_events."
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "A word or two from its title, e.g. 'dentist'."}},
        "required": ["name"],
    }

    def __init__(self, client: CalendarSet) -> None:
        self._client = client

    def run(self, name: str = "", **kwargs: Any) -> Any:
        now = datetime.now(UTC)
        return named(self._client.events_between(now, now + timedelta(days=LOOK_AHEAD_DAYS)), name)[:10]


_WHICH = {
    "summary": {"type": "string", "description": "The event's exact title, from calendar_find_event or calendar_upcoming_events."},
    "start": {"type": "string", "description": "When it starts now, exactly as those tools give it."},
}


class CalendarMoveEventTool(Tool):
    name = "calendar_move_event"
    description = (
        "Move an event to another day or time, keeping its length, place and alerts. Not one that repeats or has other people "
        "invited: it says so. Look the event up first for its exact title and start."
    )
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {**_WHICH, "new_start": {**_TIME_PARAMETER, "description": "The new start, ISO 8601 (just the date for an all-day event)."}},
        "required": ["summary", "start", "new_start"],
    }

    def __init__(self, client: CalendarSet) -> None:
        self._client = client

    def run(self, summary: str = "", start: str = "", new_start: str = "", **kwargs: Any) -> Any:
        to = _moment(self._client, new_start)
        try:
            done = self._client.move_event(summary, _moment(self._client, start), to)
        except CantChange as exc:
            return {"moved": False, "message": str(exc)}
        return {"moved": True, **done, "was": {"start": start}, "message": f"Okay, {summary} is now {said(to)}."}


class CalendarRemoveEventTool(Tool):
    name = "calendar_remove_event"
    description = (
        "Take an event off the calendar. It doesn't cancel the booking itself or tell anyone. Not one that repeats or has other "
        "people invited: it says so. Look the event up first for its exact title and start."
    )
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {"type": "object", "properties": _WHICH, "required": ["summary", "start"]}

    def __init__(self, client: CalendarSet) -> None:
        self._client = client

    def run(self, summary: str = "", start: str = "", **kwargs: Any) -> Any:
        try:
            done = self._client.delete_event(summary, _moment(self._client, start))
        except CantChange as exc:
            return {"removed": False, "message": str(exc)}
        return {"removed": True, "was": done, "message": f"Okay, {summary} is off your calendar. If there's a booking, that still needs cancelling."}


def said(at: datetime | date) -> str:
    """"on Friday 2 October at 4:00 pm"."""
    day = f"on {at:%A} {at.day} {at:%B}"
    return f"{day} at {at:%-I:%M %p}".replace("AM", "am").replace("PM", "pm") if isinstance(at, datetime) else day
