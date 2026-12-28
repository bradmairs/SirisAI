"""Morning/evening briefing (milestone 39): composes what already exists
-- calendar, weather, the proactive health/timing checks, and active
goals -- into one digest. Same shape as `ServerHealthSkill` (its own
docstring: "copy this file's shape for the next skill"): a skill that
calls existing tools through `siris.run_tool()`, no new subsystem.

Read-only and side-effect-free for everything except queued
notifications (below) -- this composes and summarizes, it doesn't decide
whether to *push* anything -- that's `POST /siris/proactive/briefing`'s
job (app/api/routes/proactive.py), same division of responsibility
milestone 19 already drew between `server_health_check` and
`POST /siris/proactive/check`.

"Goals due soon" was the original brainstorm framing, but `Goal`
(app/db/models.py) has no due-date field -- this surfaces what's still
*active* instead, an honest match for what the data actually supports
rather than inventing a due-date concept this milestone doesn't need.

Recent Plex activity (milestone 53) is the same idea applied to Tautulli:
the original brainstorm framing was "overnight activity," but
`tautulli_recent_history`'s `date` field is whatever Tautulli's API
hands back (see app/tautulli/client.py -- never parsed into a real
datetime anywhere in this codebase), so filtering to an "overnight"
window would mean inventing a time-parsing rule this milestone can't
actually verify against a real instance. Surfacing the last few plays
as-is, same "recent" framing `tautulli_recent_history` already uses, is
the honest match for what the data supports.

Queued notifications (milestone 72, an interruption controller): POST
/siris/proactive/check no longer pushes "notify"-tier warnings
immediately, it queues them (app/notify/pending.py) instead -- this is
where they're actually delivered, folded into the digest rather than
interrupting. Read AND cleared here (not just read): once a briefing has
carried them, leaving them queued would mean the next briefing repeats
stale warnings that already reached the user. `queued_notifications`
still lists what was cleared, so the response is honest about what this
particular briefing surfaced.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.skills.base import Skill

if TYPE_CHECKING:
    from app.core.siris import SirisAI


def _todays(events: Any, timezone: str) -> list[dict[str, Any]] | None:
    """Only what's on today, local time (4.65.0). The calendar tools answer for the next 24 hours, so the 7 am brief
    read tomorrow's 6 am flight out as today's. None when the calendar couldn't be read (an {"error"} answer)."""
    from app.core import clock

    if not isinstance(events, list):
        return None
    today = clock.now_local(timezone).date().isoformat()
    kept = []
    for e in events:
        start, end = str(e.get("start") or ""), str(e.get("end") or "")
        if len(start) > 10:
            try:
                moment = datetime.fromisoformat(start.replace("Z", "+00:00"))
                start = (moment.astimezone(clock.get_zone(timezone)) if moment.tzinfo else moment).isoformat()
            except ValueError:
                pass
        if start[:10] <= today or not start:   # one still running from an earlier day counts too
            kept.append({**e, "start": start or None, "end": end or None})
    return kept


def _at(event: dict[str, Any]) -> str:
    start = str(event.get("start") or "")
    return start[11:16] if len(start) > 10 else "all day"


class DailyBriefingSkill(Skill):
    name = "daily_briefing"
    description = (
        "Compose a summary of the day: weather, upcoming calendar events, recent Plex activity, any "
        "health or recurring-event warnings, queued non-urgent notifications, and active goals. "
        "Doesn't push/speak anything itself; POST /siris/proactive/briefing does that, this just "
        "builds the content -- but it does clear the queued-notification queue once read."
    )
    parameters = {"type": "object", "properties": {}, "required": []}

    def run(self, siris: "SirisAI", **kwargs: Any) -> Any:
        briefing: dict[str, Any] = {}

        # Weather/calendar are enrichment, not the point of the briefing --
        # an unreachable weather API or CalDAV server shouldn't take the
        # whole briefing down with it, same "best-effort" precedent as
        # DockerRestartContainerTool.dry_run()'s Plex session check. Caught
        # live: the first pass let a real network failure here 500 the
        # entire endpoint, losing warnings/goals that had nothing to do
        # with weather.
        if siris.tools.get("weather_current") is not None:
            try:
                briefing["weather"] = siris.run_tool("weather_current", {})
            except Exception:
                pass

        if siris.tools.get("weather_forecast") is not None:
            try:
                briefing["forecast"] = siris.run_tool("weather_forecast", {"days": 1})[0]
            except Exception:
                pass

        if siris.tools.get("calendar_upcoming_events") is not None:
            try:
                briefing["calendar"] = siris.run_tool(
                    "calendar_upcoming_events", {"days_ahead": 1}
                )
            except Exception:
                pass
            if missing := getattr(getattr(siris, "calendar", None), "unread", None):   # 4.91.0: say so, not "nothing on"
                briefing["calendars_that_could_not_be_read"] = list(missing)
        elif siris.tools.get("home_assistant_get_calendar_events") is not None:
            # No CalDAV configured: use the calendars Home Assistant already has.
            try:
                briefing["calendar"] = siris.run_tool("home_assistant_get_calendar_events", {"days": 1})
            except Exception:
                pass
        if "calendar" in briefing:
            briefing["calendar"] = _todays(briefing["calendar"], getattr(getattr(siris, "settings", None), "timezone", "UTC"))

        if siris.tools.get("home_assistant_get_todo_items") is not None:
            try:
                lists = siris.run_tool("home_assistant_get_todo_items", {})
                briefing["todo"] = [i["summary"] for lst in lists for i in lst["items"] if i.get("summary")]
            except Exception:
                pass

        try:
            from datetime import UTC, datetime, timedelta

            from app.core.clock import get_zone
            from app.reminders import apple

            zone = get_zone(siris.settings.timezone)
            end_of_day = datetime.now(zone).replace(hour=23, minute=59, second=59).astimezone(UTC)
            due = [r for r in apple.every(siris) if datetime.fromisoformat(r["due_at"]).replace(tzinfo=UTC) <= end_of_day]
            if due:
                briefing["reminders_today"] = [r["message"] for r in due]
        except Exception:
            pass

        if siris.tools.get("tautulli_recent_history") is not None:
            try:
                # 6.76: only what you watched, not the whole household's history.
                mine = siris.run_tool("tautulli_recent_history", {"length": 5, "user": "me"})
                briefing["plex_recent_activity"] = mine["history"] if isinstance(mine, dict) else mine
            except Exception:
                pass

        from app.skills.builtin.briefing_extras import briefing_lines

        briefing["extras"] = briefing_lines(siris)

        health = siris.run_tool("server_health_check", {})
        event_timing = siris.run_tool("event_timing_check", {})
        briefing["warnings"] = health["warnings"] + event_timing["warnings"]

        queued = siris.pending_notifications.list_pending()
        briefing["queued_notifications"] = [item["message"] for item in queued]

        briefing["active_goals"] = [
            g["title"] for g in siris.goals.list_goals(status="active")
        ]
        briefing["summary"] = self._compose_summary(briefing)
        if queued:   # only once they're in the brief: cleared before it, a failure lost them (4.65.0)
            siris.pending_notifications.clear()
        try:  # 6.58: what changed first, your order, what you've left out
            from app.core import clock
            from app.skills.builtin.briefing_adapt import adapt

            briefing["summary"] = adapt(siris, briefing["summary"], clock.now_local(siris.settings.timezone).date())
        except Exception:  # noqa: BLE001 - the plain brief is still a brief
            pass
        return briefing

    @staticmethod
    def _compose_summary(briefing: dict[str, Any]) -> str:
        lines: list[str] = []

        weather = briefing.get("weather")
        if weather is not None:
            if weather.get("temperature_c") is not None:
                lines.append(f"Weather: {weather['temperature_c']}°C, {weather['conditions']}.")

        forecast = briefing.get("forecast")
        if forecast is not None:
            lines.append(
                f"Forecast: {forecast['conditions']}, {forecast['low_c']}-{forecast['high_c']}°C, "
                f"{forecast['rain_chance_percent']}% chance of rain."
            )
            # 6.88: high UV, with when to cover up (UV 3+ is the Cancer Council's line; it's worth saying from 6).
            uv = forecast.get("uv_index_max")
            if uv is not None and uv >= 6:
                when = (f" from {forecast['sun_protection_from']} to {forecast['sun_protection_to']}"
                        if forecast.get("sun_protection_from") else "")
                lines.append(f"UV {uv:.0f}{when}: sunscreen, hat and shade.")

        calendar = briefing.get("calendar")
        if calendar is not None:
            if calendar:
                events = "; ".join(f"{e.get('summary') or 'Untitled'} ({_at(e)})" for e in calendar)
                lines.append(f"Today: {events}.")
            else:
                lines.append("Nothing on the calendar today.")

        todo = briefing.get("todo")
        if todo:
            lines.append(f"To-do ({len(todo)}): {', '.join(todo[:6])}.")

        reminders_today = briefing.get("reminders_today")
        if reminders_today:
            lines.append(f"Reminders today: {'; '.join(reminders_today)}.")

        plex_activity = briefing.get("plex_recent_activity")
        if plex_activity is not None:
            if plex_activity:
                watched = "; ".join(dict.fromkeys(a["title"] for a in plex_activity if a.get("title")))
                lines.append(f"You recently watched: {watched}.")
            else:
                lines.append("You haven't watched anything recently.")

        lines.extend(briefing.get("extras") or [])

        warnings = briefing["warnings"]
        lines.append(
            f"{len(warnings)} warning(s): {'; '.join(warnings)}"
            if warnings
            else "All systems normal."
        )

        queued_notifications = briefing["queued_notifications"]
        if queued_notifications:
            lines.append(f"Also since last time: {'; '.join(queued_notifications)}.")

        goals = briefing["active_goals"]
        lines.append(
            f"Active goals ({len(goals)}): {', '.join(goals)}."
            if goals
            else "No active goals."
        )

        return " ".join(lines)
