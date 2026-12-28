"""The `shopping_trip` tool (NEXT_VERSION) -- see app/household/shop.py and app/household/aisles.py."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.plugins.base import Tool, ToolPermission

_ACTIONS = ["by_section", "start", "got", "only", "skip", "again", "stop", "all_but", "take_off", "move", "bought", "place"]


class ShoppingTripTool(Tool):
    name = "shopping_trip"
    description = ("The shopping list in the order of the shop, and going through it at the shops. action: by_section (what's to get, by section; section for one, e.g. 'freezer'), "
                   "start (they're at the shops), then got (all just asked about, except items), only (just items), skip, again, stop. "
                   "all_but (they bought everything except items), take_off (items not wanted any more), move (items to another list, in to), "
                   "bought (what was bought, since/until as YYYY-MM-DD, or the last time), place (items belong in section). To add something use home_assistant_add_todo_item.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {
        "action": {"type": "string", "enum": _ACTIONS},
        "items": {"type": "array", "items": {"type": "string"}, "description": "The things meant, as they said them."},
        "section": {"type": "string", "description": "A part of the shop, e.g. 'fruit and veg', 'freezer'."},
        "to": {"type": "string", "description": "For move: the other list's name."},
        "since": {"type": "string"}, "until": {"type": "string"}}, "required": ["action"]}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, action: str = "by_section", items: list[str] | str | None = None, section: str = "", to: str = "", since: str = "", until: str = "", **kwargs: Any) -> Any:
        from app.cortex import jot
        from app.household import aisles, shop, usuals

        things = [str(i).strip() for i in (jot.items(items) if isinstance(items, str) else items or []) if str(i).strip()]
        if action in ("only", "all_but", "take_off", "move", "place") and not things:
            raise ValueError("Say which things.")
        if action == "by_section":
            return shop.by_section(self._siris, section)
        if action == "start":
            return shop.start(self._siris)
        if action in ("got", "only", "skip", "again", "stop"):
            return shop.step(self._siris, action, things)
        if action == "all_but":
            return shop.got_all_but(self._siris, things)
        if action == "take_off":
            return shop.take_off(self._siris, things)
        if action == "move":
            if not to.strip():
                raise ValueError("Say which list to move it to.")
            return shop.move(self._siris, things, to)
        if action == "place":
            rows = [aisles.put(self._siris, t, section) for t in things]
            return {"placed": rows, "message": f"Okay, {shop.join(things)} {'goes' if len(things) == 1 and not shop.many(things[0]) else 'go'} under {rows[0]['section']}."}
        if action == "bought":
            try:
                usuals.watch(self._siris)   # what was ticked a minute ago counts
            except Exception:  # noqa: BLE001 - Home Assistant is away: what's known already
                pass
            return {"days": usuals.on_days(self._siris, date.fromisoformat(since) if since else None, date.fromisoformat(until) if until else None),
                    "note": "What was ticked off the shopping list, by the day it was."}
        raise ValueError(f"action is one of {', '.join(_ACTIONS)}.")


__all__ = ["ShoppingTripTool"]
