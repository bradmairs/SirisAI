"""How things are, and how they went (NEXT_VERSION): app/upkeep/checkup.py and app/planning/looking_back.py."""

from typing import Any

from app.plugins.base import Tool, ToolPermission


class _Overall(Tool):
    permission = ToolPermission.READ

    def __init__(self, siris: Any) -> None:
        self._siris = siris


class CheckEverythingTool(_Overall):
    name = "check_everything"
    description = ("Look at everything at once and say what's wrong: the internet, the server and its containers, other servers, the services SirisAI uses, things in the house "
                   "that aren't responding, backups, and warnings waiting in the inbox. For 'is anything wrong', 'any problems', 'is everything ok', 'status report'.")
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}

    def run(self, **kwargs: Any) -> Any:
        from app.upkeep import checkup

        return checkup.look(self._siris)


class LookBackTool(_Overall):
    name = "look_back"
    description = ("How the user's day or week went: calendar, tasks ticked off, workouts, walks, steps, sleep and spending, with the period before to compare. "
                   "For 'how was my day', 'how did last week go', 'summarise my week'. For the days ahead use day_plan or week_ahead.")
    parameters = {"type": "object", "properties": {"period": {"type": "string", "enum": ["today", "yesterday", "this-week", "last-week"], "description": "Defaults to today."}}, "required": []}

    def run(self, period: str = "today", **kwargs: Any) -> Any:
        from app.planning import looking_back

        return looking_back.look(self._siris, period or "today")


OVERALL_TOOLS = (CheckEverythingTool, LookBackTool)
