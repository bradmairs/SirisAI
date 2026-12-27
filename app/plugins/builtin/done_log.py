"""Tools for app/household/done_log.py (NEXT_VERSION)."""

from typing import Any

from app.plugins.base import ToolPermission
from app.plugins.builtin.around import _args, _Mine, _text


class DidItTool(_Mine):
    name = "did_it"
    description = ("Keep a note that the user did a job or chore, with the day, so they can ask when they last did it: 'I changed the water filter', 'I "
                   "mowed the lawn on Saturday'. Not for health, workouts, spending or work, which are kept elsewhere.")
    permission = ToolPermission.SAFE_ACTION
    parameters = _args(what=_text("What they did, in the past tense: 'changed the water filter'."), on=_text("YYYY-MM-DD. Defaults to today."),
                       remove={"type": "integer", "description": "Instead: the id of one to take back."})

    def run(self, what: str = "", on: str = "", remove: int | None = None, **kwargs: Any) -> Any:
        from app.household import done_log

        return done_log.remove(self._siris, int(remove)) if remove else done_log.add(self._siris, what, on)


class WhenLastTool(_Mine):
    name = "when_last"
    description = ("When the user last did a job or chore they've told SirisAI about, and how often they usually do. For 'when did I last change the water "
                   "filter'. With no `what`: the ones that have gone longer than usual. For shops, walks, workouts and dinners use sirisos_facts.")
    permission = ToolPermission.READ
    parameters = _args(what=_text("The job, e.g. 'change the water filter'. Leave out for what's overdue."))

    def run(self, what: str = "", **kwargs: Any) -> Any:
        from app.household import done_log

        if not what.strip():
            return {"overdue": done_log.due(self._siris)}
        return done_log.last(self._siris, what) or {"text": f"I haven't been told about that: {what}.", "on": None}


__all__ = ["DidItTool", "WhenLastTool"]
