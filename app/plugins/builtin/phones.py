"""The household's phones and the trip home, for the model and app/cortex/phones.py (4.105.0)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.plugins.base import Tool, ToolPermission

if TYPE_CHECKING:
    from app.core.siris import SirisAI

_WHO = {"type": "string", "description": "Someone in the household, by first name. Leave out for the person asking."}


class PhoneRingTool(Tool):
    name = "phone_ring"
    description = "Ring a household phone loudly so it can be found, even on silent ('find my phone', 'ring Sam's phone')."
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"who": _WHO}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, who: str | None = None, **kwargs: Any) -> Any:
        from app.household import phones

        return phones.ring(self._siris, who)


class PhoneMessageTool(Tool):
    name = "phone_message"
    description = (
        "Show a short message on the phone of someone in the household ('tell Sam I'm running late'). Only people in Home "
        "Assistant, not other contacts; it isn't an SMS and they can't answer it."
    )
    permission = ToolPermission.CONFIRM_REQUIRED   # a wrong name or a misheard message can't be taken back
    parameters = {"type": "object", "properties": {"who": {**_WHO, "description": "Who it's for, by first name."},
                                                   "message": {"type": "string", "description": "What it says, in the sender's own words."}}, "required": ["who", "message"]}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, who: str = "", message: str = "", **kwargs: Any) -> Any:
        from app.household import phones

        if not who.strip():
            raise ValueError("Say who it's for.")
        return phones.message(self._siris, who, message)


class PhoneBatteryTool(Tool):
    name = "phone_battery"
    description = "How much battery a household phone has, and whether it's charging."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"who": _WHO}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, who: str | None = None, **kwargs: Any) -> Any:
        from app.household import phones

        return phones.battery(self._siris, who)


class MyPlacesTool(Tool):
    name = "my_places"
    description = ("Places the user goes, so the drive there can be worked out with trip_time. action: 'save' with name ('airport', \"Mum's place\") and where (a town or suburb, or a street address ending in one), "
                   "'forget' with name, or 'all'.")
    permission = ToolPermission.SAFE_ACTION
    parameters = {"type": "object", "properties": {"action": {"type": "string", "enum": ["save", "forget", "all"]}, "name": {"type": "string"}, "where": {"type": "string"}}, "required": ["action"]}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, action: str = "", name: str = "", where: str = "", **kwargs: Any) -> Any:
        from app.household import places

        if action == "save":
            return places.save(self._siris, name, where)
        if action == "forget":
            return places.forget(self._siris, name)
        if action == "all":
            return places.every(self._siris)
        raise ValueError("action is save, forget or all.")


class TripTimeTool(Tool):
    name = "trip_time"
    description = (
        "How far someone in the household is from a saved place and how long the drive takes ('how long to get to work', 'when "
        "will Sam be home', 'how's the traffic'). `traffic` false means the minutes are a rough guess from the distance. `to` is a "
        "zone in Home Assistant, a place saved with my_places, or a town."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"to": {"type": "string", "description": "home, work, another saved place, or a town. Defaults to home."}, "who": _WHO}, "required": []}

    def __init__(self, siris: "SirisAI") -> None:
        self._siris = siris

    def run(self, to: str = "home", who: str | None = None, **kwargs: Any) -> Any:
        from app.household import getting_there

        return getting_there.trip(self._siris, to or "home", who)
