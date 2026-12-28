"""Presents for people (app/people/gifts.py) and the usual shopping (app/household/usuals.py)."""

from __future__ import annotations

from typing import Any

from app.plugins.base import Tool, ToolPermission


def _text(says: str) -> dict[str, str]:
    return {"type": "string", "description": says}


class PeopleGiftsTool(Tool):
    name = "people_gifts"
    description = ("Gift ideas for someone, and what the user has already given them. action: show (default), idea (keep an idea), given (they gave it), "
                   "forget (take one off). For 'gift idea for Dom: a cookbook', 'what can I get Dom', 'what did I give Dom last year'.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"action": {"type": "string", "enum": ["show", "idea", "given", "forget"]}, "name": _text("Who it's for."), "what": _text("The present, as they said it."),
                                                   "occasion": _text("birthday, Christmas... if said."), "on": _text("The day it was given, YYYY-MM-DD, if not today.")}, "required": ["name"]}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, name: str = "", action: str = "show", what: str = "", occasion: str = "", on: str = "", **kwargs: Any) -> Any:
        from app.people import gifts, service

        if action in ("idea", "given"):
            return gifts.add(self._siris, name, what, action == "given", occasion, on)
        if action == "forget":
            return gifts.drop(self._siris, name, what)
        if not gifts.who(name):
            raise ValueError("Say who it's for.")
        found = gifts.of(self._siris, name)
        return {**found, "from_notes": [i for i in service.gift_ideas(self._siris, name) if i not in found["ideas"]]}


class ShoppingUsualsTool(Tool):
    name = "shopping_usuals"
    description = ("What the user usually buys and what's probably running low, learned from their shopping list: how often each thing is bought and when it was last. "
                   "For 'what am I running low on', 'what do I usually buy', 'when did I last buy milk'. It only looks: adding is home_assistant_add_todo_item.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"item": _text("Optional: one thing, e.g. 'milk'.")}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, item: str = "", **kwargs: Any) -> Any:
        from app.household import usuals

        return usuals.report(self._siris, item)


PRESENT_TOOLS = (PeopleGiftsTool, ShoppingUsualsTool)
