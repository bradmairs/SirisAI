"""The `public_holidays` tool (NEXT_VERSION) -- see app/planning/holidays.py."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.plugins.base import Tool, ToolPermission


class PublicHolidaysTool(Tool):
    name = "public_holidays"
    description = ("Public holidays where the user lives, between two dates (the next 12 months by default). Use it for any question about public holidays, bank holidays or long weekends: "
                   "never answer those from memory.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"start": {"type": "string", "description": "YYYY-MM-DD; defaults to today."}, "end": {"type": "string", "description": "YYYY-MM-DD"}}, "required": []}

    def __init__(self, siris: Any) -> None:
        self._siris = siris

    def run(self, start: str = "", end: str = "", **kwargs: Any) -> Any:
        from app.core import clock
        from app.planning import holidays

        zone = self._siris.settings.timezone
        first = date.fromisoformat(start[:10]) if start else clock.now_local(zone).date()
        last = min(date.fromisoformat(end[:10]) if end else first + timedelta(days=366), first + timedelta(days=366 * 3))
        found = holidays.between(zone, first, last)
        place = holidays.where(zone)
        if found is None or place is None:
            raise ValueError(f"I can't tell whose public holidays to use from the time zone {zone}. Set it to your own, like Australia/Melbourne.")
        return {"where": place[2], "from": first.isoformat(), "to": last.isoformat(), "holidays": found}
