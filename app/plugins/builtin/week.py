"""The week ahead and finding time in it (app/planning/week.py, NEXT_VERSION)."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.core import clock
from app.plugins.base import Tool, ToolPermission


class WeekAheadTool(Tool):
    name = "week_ahead"
    description = (
        "The week ahead, day by day: calendar events, what overlaps, bills due, parcels, birthdays, reminders and the weather when it matters. "
        "For 'what does my week look like', 'help me plan my week', 'what's on next week'. For one day use calendar_upcoming_events."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"next_week": {"type": "boolean", "description": "Monday to Sunday of next week, instead of the next seven days."}}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, next_week: bool = False, **kwargs: Any) -> Any:
        from app.planning import week

        today = clock.now_local(self._siris.settings.timezone).date()
        found = week.look(self._siris, week.next_week(today) if next_week else today)
        return {**found, "text": week.spoken(found, today)}


class CalendarFindFreeTimeTool(Tool):
    name = "calendar_find_free_time"
    description = (
        "Find gaps in the user's calendars that are long enough for something: up to three, on different days. For 'find an hour this week for "
        "the gym', 'when could I fit in a two hour site visit'. Then offer them, and calendar_create_event with the one they choose."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "minutes": {"type": "integer", "description": "How long, in minutes. Defaults to 60."},
            "from_date": {"type": "string", "description": "First day, like 2026-12-28. Defaults to today."},
            "to_date": {"type": "string", "description": "Last day. Defaults to a week later."},
            "part": {"type": "string", "enum": ["morning", "afternoon", "evening"], "description": "Leave out for 9 am to 6 pm."},
        },
        "required": [],
    }

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, minutes: int = 60, from_date: str = "", to_date: str = "", part: str | None = None, **kwargs: Any) -> Any:
        from app.planning import week

        first = date.fromisoformat(from_date[:10]) if from_date else datetime.now(UTC).astimezone(clock.get_zone(self._siris.settings.timezone)).date()
        last = date.fromisoformat(to_date[:10]) if to_date else first + timedelta(days=6)
        if last < first:
            raise ValueError("The last day is before the first.")
        return week.free_time(self._siris, minutes, first, last, part)
