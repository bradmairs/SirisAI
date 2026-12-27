"""Look into something and get back to you (app/cortex/errands.py, NEXT_VERSION)."""

from typing import Any

from app.core.user_context import get_current_conversation_id
from app.plugins.base import Tool, ToolPermission


class LookIntoTool(Tool):
    name = "look_into"
    description = (
        "Research a public question on the web in the background and tell the user when it's done, in a few minutes: comparisons, 'what's the best', "
        "rules and prices, anything that needs several pages read. For 'look into X and get back to me'. For a quick fact use web_search now. Not for the "
        "user's own home, servers, email, calendar or notes."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {"what": {"type": "string", "description": "The whole question on its own, without names or details of the user. It's searched for as it is."}},
        "required": ["what"],
    }

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, what: str = "", **kwargs: Any) -> Any:
        from app.cortex import errands

        return errands.start(self._siris, what, get_current_conversation_id())


class ErrandsTool(Tool):
    name = "errands"
    description = "What SirisAI is looking into in the background, and what it found out lately. For 'what did you find out about X', 'are you still looking into that'."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, **kwargs: Any) -> Any:
        from app.cortex import errands

        return errands.listing(self._siris)


class CancelErrandTool(Tool):
    name = "cancel_errand"
    description = "Stop looking into something (id from errands; leave it out for all of them)."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"id": {"type": "integer"}}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, id: int | None = None, **kwargs: Any) -> Any:  # noqa: A002
        from app.cortex import errands

        gone = errands.cancel(self._siris, id)
        return {"stopped": gone, "message": f"Okay, I've stopped looking into {' and '.join(gone)}." if gone else "I wasn't looking into anything."}
