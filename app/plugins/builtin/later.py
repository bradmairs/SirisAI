"""Things to do later, once (app/cortex/later.py, 4.85.0)."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI


class DoLaterTool(Tool):
    name = "do_later"
    description = (
        "Do one home action later, once: 'turn the heater off in 30 minutes', 'lights off at 11'. Give the tool and its arguments "
        "(e.g. home_assistant_call_service with a real entity_id) and in_minutes or at. Not for reminders (set_reminder), "
        "and not for something that repeats (home_assistant_create_automation)."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "tool_name": {"type": "string", "description": "The tool to run then."},
            "arguments": {"type": "object", "description": "Its arguments."},
            "in_minutes": {"type": "number", "description": "How many minutes from now."},
            "at": {"type": "string", "description": "Or the local date and time, e.g. '2026-09-27T23:00'."},
            "what": {"type": "string", "description": "What it does, in a few words: 'turn the heater off'."},
        },
        "required": ["tool_name", "arguments"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, tool_name: str = "", arguments: dict[str, Any] | None = None, in_minutes: float | None = None, at: str = "", what: str = "", **kwargs: Any) -> Any:
        from app.cortex import later

        now = datetime.now(UTC)
        if at:
            when = datetime.fromisoformat(at)
            when = when if when.tzinfo else when.replace(tzinfo=clock.get_zone(self._siris.settings.timezone))
        elif in_minutes:
            when = now + timedelta(minutes=float(in_minutes))
        else:
            raise ValueError("Say when: in_minutes, or at.")
        return later.add(self._siris, tool_name, arguments or {}, when, what)


class PlannedActionsTool(Tool):
    name = "planned_actions"
    description = "What SirisAI has been asked to do later, or when something happens, and when. For 'what's planned?' or 'is the heater still going off?'."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.cortex import plans

        zone = clock.get_zone(self._siris.settings.timezone)
        return [{k: datetime.fromisoformat(v).astimezone(zone).isoformat() if k in ("at", "until") else v.partition(":")[2] if k == "id" else v
                 for k, v in r.items() if v is not None and k != "broken"} for r in plans.everything(self._siris)]


class HomeRecapTool(Tool):
    name = "home_recap"
    description = ("What happened at home over a while: who came and went, doors opened, the doorbell, what SirisAI did by itself, what's new in the inbox and what's open now. "
                   "For 'what happened while I was out', 'did anyone come home yesterday', 'what happened last night'.")
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {"start": {"type": "string", "description": "From this local date and time. Leave it out for the last time the user was out."},
                       "end": {"type": "string", "description": "Optional: to this one. Defaults to now."}},
        "required": [],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, start: str = "", end: str = "", **kwargs: Any) -> Any:
        from app.cortex import recap

        zone, now = clock.get_zone(self._siris.settings.timezone), datetime.now(UTC)

        def moment(text: str) -> datetime:
            at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
            return (at if at.tzinfo else at.replace(tzinfo=zone)).astimezone(UTC)

        until = min(moment(end), now) if end else now
        out = None if start else recap.last_out(self._siris, now)
        since = moment(start) if start else out[0] if out else now - timedelta(hours=12)
        if out and not end:
            until = out[1]
        since = max(since, now - timedelta(days=10))
        if since >= until:
            raise ValueError("The end has to be after the start, and within the last ten days.")
        found = recap.look_back(self._siris, since, until)
        for rows in (found["people"], found["doors"], found["locks"], found["alarms"]):   # in the house's own time
            for row in rows:
                for one in [row, *row.get("moves", [])]:
                    for key in ("at", "last"):
                        if one.get(key):
                            one[key] = moment(one[key]).astimezone(zone).isoformat(timespec="seconds")
        for key in ("from", "to"):
            found[key] = moment(found[key]).astimezone(zone).isoformat(timespec="seconds")
        found["bell"] = [moment(b).astimezone(zone).isoformat(timespec="seconds") for b in found["bell"]]
        return found


class CancelPlannedActionTool(Tool):
    name = "cancel_planned_action"
    description = "Cancel something SirisAI was going to do later: its id from planned_actions, or words from it ('heater')."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"which": {"type": "string", "description": "Its id, or words such as 'heater'."}}, "required": ["which"]}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, which: Any = "", **kwargs: Any) -> Any:
        from app.cortex import later

        gone = later.cancel(self._siris, which)
        return {"cancelled": [e["what"] for e in gone],
                "message": f"Okay, I won't {' or '.join(e['what'] for e in gone)}." if gone else "There's nothing like that waiting."}


class WhenHappensTool(Tool):
    name = "when_happens"
    description = (
        "Do something, or tell the user, once, the next time something is so in Home Assistant: 'when Sam gets home turn on the hall light', 'turn the heater off "
        "when the study gets to 21', 'tell me if the garage is open for 10 minutes'. Not for a time (do_later) and not for every time "
        "(home_assistant_create_automation). It stops waiting after a week."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "entities": {"type": "array", "items": {"type": "string"}, "description": "The real entity_ids to watch, usually one."},
            "to_state": {"type": "array", "items": {"type": "string"}, "description": "It's so in any of these states, e.g. ['home'] or ['on']."},
            "not_state": {"type": "array", "items": {"type": "string"}, "description": "Or in any state but these: ['home'] for leaving."},
            "above": {"type": "number", "description": "Or a number at or above this."},
            "below": {"type": "number", "description": "Or at or below this."},
            "attribute": {"type": "string", "description": "Optional: an attribute instead of the state, e.g. current_temperature."},
            "minutes": {"type": "number", "description": "Optional: only after it's been so for this long."},
            "when": {"type": "string", "description": "What's waited for, in words: 'Sam gets home'."},
            "do": {"type": "array", "items": {"type": "object"}, "description": "What to do: [{'tool': 'home_assistant_call_service', 'arguments': {...}}]."},
            "what": {"type": "string", "description": "What that does, in words: 'turn the Hall Light on'."},
            "tell": {"type": "string", "description": "Or the message to send."},
            "until": {"type": "string", "description": "Optional: stop waiting then, ISO 8601, e.g. for 'tonight'."},
        },
        "required": ["entities", "when"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, entities: Any = None, when: str = "", do: Any = None, what: str = "", tell: str = "", to_state: Any = None, not_state: Any = None,
            above: float | None = None, below: float | None = None, attribute: str = "", minutes: float = 0, any_of: bool = False, next_time: bool | None = None, until: str = "", **kwargs: Any) -> Any:
        from app.cortex import whenever

        def many(value: Any) -> list[str]:
            return [str(v) for v in (value if isinstance(value, list) else [value] if value not in (None, "") else [])]

        steps: list[dict[str, Any]] = [{"tool": str(s.get("tool") or s.get("tool_name") or ""), "arguments": s.get("arguments") if isinstance(s.get("arguments"), dict) else {}}
                 for s in (do if isinstance(do, list) else [do] if isinstance(do, dict) else []) if isinstance(s, dict)]
        test = {"entities": many(entities), "is": many(to_state), "not": many(not_state), "above": None if above is None else float(above), "below": None if below is None else float(below),
                "attribute": str(attribute or ""), "for": float(minutes or 0) or None, "any": bool(any_of) or None,
                "edge": (next_time if next_time is not None else not minutes and above is None and below is None) or None}
        return whenever.add(self._siris, test, str(when or "it happens"), steps, str(tell or ""), str(what or ""), until=str(until or ""))


class ScheduleChangeTool(Tool):
    """4.103.0: only the automations SirisAI made, and all of it can be put back."""

    name = "schedule_change"
    description = ("Pause, resume, or skip one day of something SirisAI set up to happen at set times ('pause the porch light schedule', "
                   "'don't turn the heater on tomorrow'). Get automation_id from planned_actions (kind every).")
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["pause", "resume", "skip", "unskip"], "description": "skip leaves out one day; unskip takes that back."},
            "automation_id": {"type": "string", "description": "Its id from planned_actions."},
            "day": {"type": "string", "description": "For skip: the local date, YYYY-MM-DD. Leave it out for today."},
        },
        "required": ["action", "automation_id"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, action: str = "", automation_id: str = "", day: str | None = None, **kwargs: Any) -> Any:
        from app.cortex import schedules

        return schedules.change(self._siris, action, str(automation_id), day)


class ScheduleMoveTool(Tool):
    name = "schedule_move"
    description = "Change the time of day something SirisAI set up runs at ('change the heater schedule to 6:30'). Get automation_id from planned_actions (kind every)."
    permission = ToolPermission.CONFIRM_REQUIRED   # like making one: it goes on by itself from then on
    parameters = {
        "type": "object",
        "properties": {
            "automation_id": {"type": "string", "description": "Its id from planned_actions."},
            "at": {"type": "string", "description": "The new time, HH:MM in 24 hours."},
            "name": {"type": "string", "description": "What it does, for the question asked first."},
        },
        "required": ["automation_id", "at"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, automation_id: str = "", at: str = "", name: str = "", **kwargs: Any) -> Any:
        from app.cortex import schedules

        return schedules.move(self._siris, str(automation_id), at)


LATER_TOOLS = (HomeRecapTool, WhenHappensTool, DoLaterTool, PlannedActionsTool, CancelPlannedActionTool, ScheduleChangeTool, ScheduleMoveTool)
