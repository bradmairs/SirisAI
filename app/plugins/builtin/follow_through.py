"""Whether things really happened (4.107.0): app/cortex/away.py and app/household/missed.py."""

from __future__ import annotations

from typing import Any

from app.plugins.base import Tool, ToolPermission


class DoWhenBackTool(Tool):
    name = "do_when_back"
    description = ("Only when Home Assistant isn't answering: keep a home command, in the user's own words, and do it once Home Assistant is back "
                   "(within half an hour). Ask first. For a set time use do_later.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"request": {"type": "string", "description": "What they asked, as one plain command: 'turn off the heater'."}}, "required": ["request"]}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, request: str = "", **kwargs: Any) -> Any:
        from app.cortex import away

        return away.add(self._siris, request)


class AnswerWhenBackTool(Tool):
    name = "answer_when_back"
    description = ("Used by SirisAI itself after a yes, when the language model wasn't answering: keep the question and answer it once the model is back "
                   "(within three hours). Not for anything you can answer now.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"question": {"type": "string", "description": "The question, in their own words."},
                                                   "conversation_id": {"type": "string", "description": "Where it was asked."}}, "required": ["question"]}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, question: str = "", conversation_id: str | None = None, **kwargs: Any) -> Any:
        from app.cortex import ask_again

        return ask_again.add(self._siris, question, conversation_id)


class DeviceReliabilityTool(Tool):
    name = "device_reliability"
    description = ("Which home devices don't always do as they're asked: how many commands each was sent in the last four weeks, how many it missed, and whether a "
                   "second go worked. For 'which lights keep failing' or 'is the hall lamp reliable'. Only devices that missed something are listed.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"days": {"type": "integer", "description": "How far back, up to 28. Defaults to 28."}}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, days: int = 28, **kwargs: Any) -> Any:
        from app.household import missed

        return {"devices": missed.report(self._siris, max(1, min(int(days or 28), missed.KEEP_DAYS))), "counted": len(self._siris.state.get(missed.KEY) or {})}


FOLLOW_THROUGH_TOOLS = (DoWhenBackTool, DeviceReliabilityTool)
