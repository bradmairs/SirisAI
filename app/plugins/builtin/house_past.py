"""What the house did and why, for the model (4.113.0): app/cortex/cause.py, back_then.py and warming.py work these out."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core import clock
from app.cortex.house_history import FURTHEST_DAYS
from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI


class _House(Tool):
    permission = ToolPermission.READ

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def _moment(self, text: str) -> datetime:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return (at if at.tzinfo else at.replace(tzinfo=clock.get_zone(self._siris.settings.timezone))).astimezone(UTC)

    def _local(self, row: dict[str, Any], *keys: str) -> None:
        for key in keys:
            if row.get(key):
                row[key] = self._moment(row[key]).astimezone(clock.get_zone(self._siris.settings.timezone)).isoformat(timespec="seconds")

    def _entity(self, said: str) -> str:
        from app.plugins.builtin.home_assistant import find_by_name

        ha = self._siris._home_assistant_client  # noqa: SLF001
        if ha.get_state_or_none(said) is not None:   # type: ignore[union-attr]
            return said
        found = find_by_name(ha, said.partition(".")[2] or said, None)   # type: ignore[arg-type]
        if len(found) != 1:
            raise ValueError(f"There's no one thing called '{said}' in Home Assistant. Look it up with home_assistant_list_entities.")
        return str(found[0]["entity_id"])


class HomeWhyTool(_House):
    name = "home_why"
    description = ("Who or what last switched, opened or locked something in the house, and why: SirisAI itself, an automation and what set it off, a person in Home Assistant, or (for a door) who came or went then. "
                   "For 'why did the hall light come on', 'who turned off the heater', 'who opened the back door'. `by` is null when nothing knows: say so, never guess.")
    parameters = {
        "type": "object",
        "properties": {"entity_id": {"type": "string", "description": "The entity, e.g. 'light.hall', or its name."},
                       "states": {"type": "array", "items": {"type": "string"}, "description": "Optional: only its last change to one of these, e.g. ['on']."}},
        "required": ["entity_id"],
    }

    def run(self, entity_id: str = "", states: Any = None, **kwargs: Any) -> Any:
        from app.cortex import cause

        found = cause.find(self._siris, self._entity(entity_id), [str(s) for s in states] if isinstance(states, list) and states else None)
        found["answer"] = cause.cause_said(found) or None
        self._local(found, "at")
        return found


class HomeThenTool(_House):
    name = "home_then"
    description = ("How the house was at a past time (`at`): what was on or open, who was home, each room's temperature. Or, with `start` (and `end`), everything that switched, opened, came or went between. "
                   "`what`='movement' with a room: whether anyone was in it. For 'what was on at 11 last night', 'what changed in the last hour', 'was anyone in the kitchen at 3am'. Up to ten days back.")
    parameters = {
        "type": "object",
        "properties": {"at": {"type": "string", "description": "A local date and time, e.g. 2026-12-27T23:00."}, "start": {"type": "string", "description": "Or from this one."},
                       "end": {"type": "string", "description": "To this one. Defaults to now."}, "room": {"type": "string", "description": "Only this room, as Home Assistant names it."},
                       "what": {"type": "string", "enum": ["changes", "movement", "lights"], "description": "With start: changes (the default), movement in the room, or how long each light was on."}},
        "required": [],
    }

    def run(self, at: str = "", start: str = "", end: str = "", room: str = "", what: str = "", **kwargs: Any) -> Any:
        from app.cortex import back_then, here

        now = datetime.now(UTC)
        if at:
            found = back_then.at_time(self._siris, self._moment(at), room)
            self._local(found, "at")
            return found
        if not start:
            raise ValueError("Give a time (at), or a start.")
        since, until = max(self._moment(start), now - timedelta(days=FURTHEST_DAYS)), min(self._moment(end), now) if end else now
        if since >= until:
            raise ValueError("The end has to be after the start, and within the last ten days.")
        if what == "movement":
            if not room:
                raise ValueError("Say which room.")
            seen = back_then.movement(self._siris, room, since, until)
            self._local(seen, "first", "last")
            return {"room": room, "movement": seen}
        if what == "lights":
            return {"lights": back_then.lights_through(self._siris, since, until)}
        rows = back_then.changed(self._siris, since, until)
        inside = here.inside(self._siris, room) if room else None
        rows = [r for r in rows if inside is None or r["entity_id"] in inside]
        for r in rows:
            self._local(r, "at")
        return {"changed": rows[-120:], "count": len(rows)}


class HomeWarmthTool(_House):
    name = "home_warmth"
    description = ("How warm a room is and why: its temperature against the other rooms and outside, windows open, its heater and since when, and how fast that heater really warms it (`rate`, degrees an hour, from the last ten days). "
                   "For 'why is the office so cold', 'how long to heat the bedroom to 21', 'is the heater working'. Leave the room out for the whole house.")
    parameters = {"type": "object", "properties": {"room": {"type": "string", "description": "The room, as Home Assistant names it."}}, "required": []}

    def run(self, room: str = "", **kwargs: Any) -> Any:
        from app.cortex import warming

        found = warming.about(self._siris, room)
        self._local(found, "since", "off_since")
        return found


class NotificationsLatelyTool(_House):
    name = "notifications_lately"
    description = "What SirisAI sent to the user's phone lately, newest first, word for word, and whether it was pushed, held or said out loud. For 'what was that notification', 'what did you send me today'."
    parameters = {"type": "object", "properties": {"hours": {"type": "number", "description": "How far back. Defaults to 48."}}, "required": []}

    def run(self, hours: float = 48, **kwargs: Any) -> Any:
        from app.learning.stumbles import _yours
        from app.notify import sent

        if not _yours():
            raise ValueError("Those go to someone else's phone.")
        rows = [dict(r) for r in sent.lately(self._siris, float(hours or 48))]
        for r in rows:
            self._local(r, "at")
        return {"sent": rows}


HOUSE_TOOLS = (HomeWhyTool, HomeThenTool, HomeWarmthTool)

__all__ = ["HOUSE_TOOLS", "HomeThenTool", "HomeWarmthTool", "HomeWhyTool", "NotificationsLatelyTool"]
