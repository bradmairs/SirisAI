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
        from app.cortex import later, whenever

        zone = clock.get_zone(self._siris.settings.timezone)
        return [*({"id": e["id"], "what": e["what"], "at": datetime.fromisoformat(e["at"]).astimezone(zone).isoformat()} for e in later.waiting(self._siris)),
                *({"id": e["id"], "what": e["do"], "when": e["when"], "until": datetime.fromisoformat(e["until"]).astimezone(zone).isoformat()} for e in whenever.waiting(self._siris))]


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
        },
        "required": ["entities", "when"],
    }

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, entities: Any = None, when: str = "", do: Any = None, what: str = "", tell: str = "", to_state: Any = None, not_state: Any = None,
            above: float | None = None, below: float | None = None, attribute: str = "", minutes: float = 0, any_of: bool = False, next_time: bool | None = None, **kwargs: Any) -> Any:
        from app.cortex import whenever

        def many(value: Any) -> list[str]:
            return [str(v) for v in (value if isinstance(value, list) else [value] if value not in (None, "") else [])]

        steps: list[dict[str, Any]] = [{"tool": str(s.get("tool") or s.get("tool_name") or ""), "arguments": s.get("arguments") if isinstance(s.get("arguments"), dict) else {}}
                 for s in (do if isinstance(do, list) else [do] if isinstance(do, dict) else []) if isinstance(s, dict)]
        test = {"entities": many(entities), "is": many(to_state), "not": many(not_state), "above": None if above is None else float(above), "below": None if below is None else float(below),
                "attribute": str(attribute or ""), "for": float(minutes or 0) or None, "any": bool(any_of) or None,
                "edge": (next_time if next_time is not None else not minutes and above is None and below is None) or None}
        return whenever.add(self._siris, test, str(when or "it happens"), steps, str(tell or ""), str(what or ""))


LATER_TOOLS = (WhenHappensTool, DoLaterTool, PlannedActionsTool, CancelPlannedActionTool)
