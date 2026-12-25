"""Things to do later, once (app/cortex/later.py, NEXT_VERSION)."""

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
    description = "What SirisAI has been asked to do later, and when. For 'what's planned?' or 'is the heater still going off?'."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.cortex import later

        zone = clock.get_zone(self._siris.settings.timezone)
        return [{"id": e["id"], "what": e["what"], "at": datetime.fromisoformat(e["at"]).astimezone(zone).isoformat()} for e in later.waiting(self._siris)]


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


LATER_TOOLS = (DoLaterTool, PlannedActionsTool, CancelPlannedActionTool)
