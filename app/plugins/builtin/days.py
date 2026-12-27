"""Your day in one answer, timers you can pause, and what was asked or reminded (NEXT_VERSION).

- **day_plan**: "what do I need to do today?", "what's my plan for tomorrow?": the calendar, open tasks from SirisOS, reminders,
  bills due and the weather, together. What couldn't be read is said.
- **timer_control**: "pause the timer", "resume the pasta timer", "cancel all my timers" (app/reminders/paused.py).
- **reminders_sent**: "what did you remind me about today?".
- **asked_lately**: "what did I ask you yesterday?".
- **docker_usage**: "which container uses the most memory?".
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.core import clock
from app.plugins.base import Tool, ToolPermission

logger = logging.getLogger(__name__)

_DAY = {"type": "string", "description": "'today' (default), 'tomorrow', 'yesterday' or YYYY-MM-DD."}


class _Mine(Tool):
    def __init__(self, siris: Any) -> None:
        self._siris = siris


def the_day(siris: Any, said: str | None, now: datetime | None = None) -> date:
    today = (now or datetime.now(UTC)).astimezone(clock.get_zone(siris.settings.timezone)).date()
    word = (said or "today").strip().lower()
    return {"today": today, "tomorrow": today + timedelta(days=1), "yesterday": today - timedelta(days=1)}.get(word) or date.fromisoformat(word)


def _bounds(siris: Any, day: date) -> tuple[datetime, datetime]:
    zone = clock.get_zone(siris.settings.timezone)
    return datetime(day.year, day.month, day.day, tzinfo=zone).astimezone(UTC), datetime.combine(day + timedelta(days=1), datetime.min.time(), zone).astimezone(UTC)


def day_plan(siris: Any, day: date, now: datetime | None = None) -> dict[str, Any]:
    """{date, events, tasks, overdue, reminders, bills, weather, couldnt_check}: a part is missing when it isn't set up."""
    from app.cortex import jot
    from app.sirisos.client import SirisOSError

    now = now or datetime.now(UTC)
    zone = clock.get_zone(siris.settings.timezone)
    today = now.astimezone(zone).date()
    hidden = siris.restricted_tool_names_to_exclude() | siris._guest_hidden_tools()  # noqa: SLF001
    out: dict[str, Any] = {"date": day.isoformat(), "couldnt_check": []}
    ahead = (day - today).days

    def read(tool: str, what: str, **arguments: Any) -> Any:
        found = siris.tools.get(tool)
        if found is None or tool in hidden:
            return None
        try:
            return found.run(**arguments)
        except SirisOSError as exc:
            if "HTTP 422" not in str(exc):   # an older SirisOS doesn't share tasks: that isn't a fault
                out["couldnt_check"].append(what)
        except Exception:  # noqa: BLE001 - the rest of the day is still worth having
            logger.info("The day's plan couldn't read %s", tool, exc_info=True)
            out["couldnt_check"].append(what)
        return None

    if (events := read("calendar_upcoming_events", "your calendar", days_ahead=ahead + 1)) is not None:
        out["events"] = []
        for e in events:
            start = str(e.get("start") or "")
            if not start:
                continue
            begins = datetime.fromisoformat(start) if "T" in start else None
            begins = begins.replace(tzinfo=begins.tzinfo or zone).astimezone(zone) if begins else None
            ends = datetime.fromisoformat(str(e["end"])) if begins and "T" in str(e.get("end") or "") else None
            ends = ends.replace(tzinfo=ends.tzinfo or zone) if ends else None
            on = begins.date() if begins else date.fromisoformat(start[:10])
            last = on if begins else max(on, date.fromisoformat(str(e.get("end") or start)[:10]) - timedelta(days=1))
            if not on <= day <= last or (ends or begins) and (ends or begins) <= now:   # type: ignore[operator]
                continue
            out["events"].append({"title": str(e.get("summary") or "something without a title").strip(), "at": begins.isoformat() if begins else None,
                                  **({"where": e["location"]} if e.get("location") else {})})
        out["events"].sort(key=lambda e: e["at"] or "")
    tasks = read("sirisos_facts", "your tasks", topic="tasks") if ahead <= 6 else None
    if isinstance(tasks, dict) and "today" in tasks:
        of_day = [*tasks["today"], *(tasks.get("week") or [])]
        out["tasks"] = [{"title": t["title"], "time": t.get("time")} for t in of_day if t.get("due") == day.isoformat()]
        out["overdue"] = [str(t["title"]) for t in tasks.get("overdue") or []] if ahead == 0 else []
    if siris.tools.get("list_reminders") is not None and "list_reminders" not in hidden:
        first, end = _bounds(siris, day)
        due = [r for r in siris.reminders.list_pending() if max(first, now) <= jot._due(r) < end and not jot._is_timer(r)]  # noqa: SLF001
        out["reminders"] = [{"message": r["message"], "at": jot._due(r).astimezone(zone).isoformat()} for r in due]  # noqa: SLF001
    if bills := read("bills_upcoming", "your bills"):
        out["bills"] = [str(b.get("label") or b.get("service")) for b in bills if b.get("due_date") == day.isoformat()]
    if 0 <= ahead <= 6 and isinstance(forecast := read("weather_forecast", "the forecast", days=ahead + 1), list):
        of_it = next((d for d in forecast if str(d.get("date") or "")[:10] == day.isoformat()), None)
        if of_it:
            out["weather"] = {k: of_it.get(k) for k in ("conditions", "low_c", "high_c", "rain_chance_percent")}
    return out


class DayPlanTool(_Mine):
    name = "day_plan"
    description = ("One day of the user's, together: what's in the calendar, tasks due (and overdue), reminders, bills due and the weather. For 'what do I need to "
                   "do today', 'what's my plan for tomorrow', 'summarise my day'. couldnt_check names what didn't answer: say so.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"day": _DAY}, "required": []}

    def run(self, day: str | None = None, **kwargs: Any) -> Any:
        return day_plan(self._siris, the_day(self._siris, day))


class TimerControlTool(_Mine):
    name = "timer_control"
    description = ("Pause a running timer, carry a paused one on, or cancel every timer. Leave reminder_id out when there's only one. For adding time use change_reminder.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["pause", "resume", "cancel_all"], "description": "What to do."},
        "reminder_id": {"type": "integer", "description": "The timer's id, from list_reminders, or the id a pause gave. Only when there are several."}}, "required": ["action"]}

    def run(self, action: str = "", reminder_id: int | None = None, **kwargs: Any) -> Any:
        from app.reminders import paused

        if action == "pause":
            return paused.pause(self._siris, reminder_id)
        if action == "resume":
            return paused.resume(self._siris, reminder_id)
        if action == "cancel_all":
            return paused.cancel_all(self._siris)
        raise ValueError("action must be pause, resume or cancel_all.")


class RemindersSentTool(_Mine):
    name = "reminders_sent"
    description = "The reminders that have already gone off on a day ('what did you remind me about today?'). For the ones still to come use list_reminders."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"day": _DAY}, "required": []}

    def run(self, day: str | None = None, **kwargs: Any) -> Any:
        first, end = _bounds(self._siris, the_day(self._siris, day))
        zone = clock.get_zone(self._siris.settings.timezone)
        return [{"message": r["message"], "at": datetime.fromisoformat(r["delivered_at"]).replace(tzinfo=UTC).astimezone(zone).isoformat()}
                for r in self._siris.reminders.sent_between(first, end)]


class AskedLatelyTool(_Mine):
    name = "asked_lately"
    description = "What the user asked SirisAI on a day, in their own words, oldest first ('what did I ask you yesterday?'). To look for a subject use search_conversations."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"day": _DAY}, "required": []}
    MOST = 30

    def run(self, day: str | None = None, **kwargs: Any) -> Any:
        first, end = _bounds(self._siris, the_day(self._siris, day))
        zone = clock.get_zone(self._siris.settings.timezone)
        rows = self._siris.conversation.asked_between(first, end)
        return {"count": len(rows), "asked": [{"text": r["content"][:200], "at": r["at"].astimezone(zone).isoformat()} for r in rows[-self.MOST:]]}


class DockerUsageTool(Tool):
    name = "docker_usage"
    description = "How much processor and memory each running container is using now, the most first ('which container uses the most memory?', 'is anything using a lot of CPU?')."
    permission = ToolPermission.READ
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: Any) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        return self._client.usage()


DAY_TOOLS = (DayPlanTool, TimerControlTool, RemindersSentTool, AskedLatelyTool)
