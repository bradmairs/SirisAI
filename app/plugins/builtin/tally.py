"""Keeping count of anything (app/household/tally.py)."""

from __future__ import annotations

from typing import Any

from app.plugins.base import Tool, ToolPermission


class KeepCountTool(Tool):
    name = "keep_count"
    description = ("Keep count of something the user does: push ups, pages read, minutes of guitar. action: add (default; 'I did 30 push ups'), change (the last one was really this many), "
                   "aim (a target: 100 push ups a week; number 0 removes it), remove (by id), forget (everything counted under that name), restore (undo forget). To look, use counted. Not for steps, water, coffee, weight, sleep, gym sets or money, which are kept elsewhere.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["add", "change", "aim", "remove", "forget", "restore"]}, "what": {"type": "string", "description": "What's counted, in the plural: 'push ups', or 'guitar' with minutes."},
        "number": {"type": "number"}, "minutes": {"type": "boolean", "description": "True when the number is minutes of it."}, "on": {"type": "string", "description": "YYYY-MM-DD. Defaults to today."},
        "per": {"type": "string", "enum": ["day", "week", "month"], "description": "For aim."}, "id": {"type": "integer", "description": "For remove."}}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, action: str = "add", what: str = "", number: float = 0, minutes: bool = False, on: str = "", per: str = "week", id: int = 0, **kwargs: Any) -> Any:  # noqa: A002 - the argument's name
        from app.household import tally

        if action == "remove":
            return tally.remove(self._siris, int(id))
        if action == "forget":
            return tally.forget(self._siris, what)
        if action == "restore":
            return tally.restore(self._siris)
        if action == "change":
            return tally.change(self._siris, float(number))
        if action == "aim":
            return tally.aim(self._siris, what, float(number), per, bool(minutes))
        return tally.add(self._siris, what, float(number), on, bool(minutes))


class CountedTool(Tool):
    name = "counted"
    description = ("How many of something the user has told you they did (push ups, pages, minutes of guitar), for a period, with their best day and target. "
                   "For 'how many push ups this week'. With no `what`: everything that's counted.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"what": {"type": "string"}, "period": {"type": "string", "enum": ["today", "yesterday", "this week", "last week", "this month", "last month", "this year", "ever"]}}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, what: str = "", period: str = "today", **kwargs: Any) -> Any:
        from app.household import tally

        return tally.report(self._siris, what, period)


__all__ = ["CountedTool", "KeepCountTool"]
