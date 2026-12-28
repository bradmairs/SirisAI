"""The `my_lists` tool (NEXT_VERSION) -- see app/household/own_lists.py."""

from __future__ import annotations

from typing import Any

from app.plugins.base import Tool, ToolPermission

_HOW = ("make", "add", "tick", "untick", "remove", "show", "all", "again", "walk", "delete", "restore")


class MyListsTool(Tool):
    name = "my_lists"
    description = (
        "The user's own lists, kept by SirisAI: packing lists, checklists, presents, things to ask someone. NOT the shopping list or to-do lists (those are Home Assistant's) "
        "and not tasks with a date. action: 'make' with name and items (suggest sensible items yourself when asked for ideas), 'add', 'tick', 'untick' or 'remove' with items, "
        "'show', 'all' (which lists there are), 'again' (untick everything to reuse it), 'walk' (go through it one at a time), 'delete', 'restore' (the last one deleted)."
    )
    permission = ToolPermission.SAFE_ACTION
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(_HOW)},
            "name": {"type": "string", "description": "The list, e.g. 'packing list for Bali'. Leave out for the one just used."},
            "items": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["action"],
    }

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, action: str = "", name: str = "", items: list[str] | None = None, reply: str = "", only_left: bool = False, **kwargs: Any) -> Any:
        from app.household import own_lists as lists

        s, items = self._siris, [str(i) for i in items or [] if str(i).strip()]
        if reply:
            return {**lists.reply(s, reply), "as_is": True}
        if action in ("add", "tick", "untick", "remove") and not items:
            raise ValueError("Say what, in items.")
        if action == "make":
            return lists.make(s, name, items)
        if action == "add":
            return lists.add(s, items, name or None)
        if action in ("tick", "untick", "remove"):
            return lists.change(s, action, items, name or None)
        if action == "show":
            return lists.show(s, name or None, only_left)
        if action == "walk":
            return {**lists.walk(s, name or None), "as_is": True}
        if action in ("again", "delete"):
            return {"again": lists.again, "delete": lists.delete}[action](s, name or None)
        if action in ("all", "restore"):
            return {"all": lists.everything, "restore": lists.restore}[action](s)
        raise ValueError(f"action is one of: {', '.join(_HOW)}.")
