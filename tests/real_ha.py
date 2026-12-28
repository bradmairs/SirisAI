"""A pretend Home Assistant that answers the way the real one does (homeassistant/components/logbook/rest_api.py and
history/__init__.py), because one that hands over everything it's got hid two features that had never worked:

- a start and no end is one day from the start, not everything since;
- it forgets after ten days (`keep_days`);
- a history starts with what the state was at `start`, if it still remembers.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.home_assistant.client import HomeAssistantClient


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace(" ", "+"))


class RealHA:
    def __init__(self, now: datetime, states: list[dict[str, Any]] | None = None, keep_days: float = 10) -> None:
        self.now, self.keep_days = now, keep_days
        self.states = states or []
        self.rows: list[dict[str, Any]] = []   # {"at", "entity_id", "state", **context}
        self.asked: list[httpx.Request] = []
        self.down = False

    def add(self, entity: str, at: datetime, state: str, **context: Any) -> None:
        self.rows.append({"at": at.astimezone(UTC), "entity_id": entity, "state": str(state), **context})

    def _names(self) -> dict[str, str]:
        return {s["entity_id"]: (s.get("attributes") or {}).get("friendly_name") or s["entity_id"] for s in self.states}

    def _span(self, request: httpx.Request, start: datetime) -> tuple[datetime, datetime]:
        end = request.url.params.get("end_time")
        return start, _when(end) if end else start + timedelta(days=1)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        if self.down:
            raise httpx.ConnectError("no route to host")
        path = request.url.path
        kept = sorted((r for r in self.rows if self.now - timedelta(days=self.keep_days) <= r["at"] <= self.now), key=lambda r: r["at"])
        if path == "/api/states":
            return httpx.Response(200, json=self.states)
        if path.startswith("/api/logbook/"):
            start, end = self._span(request, _when(path.rsplit("/", 1)[1]))
            wanted = set(filter(None, request.url.params.get("entity", "").split(",")))
            names = self._names()
            return httpx.Response(200, json=[
                {"when": r["at"].isoformat(), "name": names.get(r["entity_id"], r["entity_id"]), **{k: v for k, v in r.items() if k != "at"}}
                for r in kept if start <= r["at"] < end and (not wanted or r["entity_id"] in wanted)])
        if path.startswith("/api/history/period/"):
            start, end = self._span(request, _when(path.rsplit("/", 1)[1]))
            out = []
            for entity in request.url.params["filter_entity_id"].split(","):
                mine = [r for r in kept if r["entity_id"] == entity]
                before = [r for r in mine if r["at"] <= start]
                points = ([(start, before[-1]["state"])] if before else []) + [(r["at"], r["state"]) for r in mine if start < r["at"] <= end]
                if points:
                    out.append([{"entity_id": entity, "state": points[0][1], "last_changed": points[0][0].isoformat(), "last_updated": points[0][0].isoformat()},
                                *({"state": s, "last_changed": at.isoformat()} for at, s in points[1:])])
            return httpx.Response(200, json=out)
        if path.startswith("/api/config/automation/config/"):
            return httpx.Response(200, json={"result": "ok"})
        return httpx.Response(404)

    def client(self) -> HomeAssistantClient:
        return HomeAssistantClient(base_url="http://ha", token="t", transport=httpx.MockTransport(self))


def state(entity: str, now: str = "off", name: str | None = None, **attributes: Any) -> dict[str, Any]:
    return {"entity_id": entity, "state": now, "attributes": {"friendly_name": name or entity.split(".", 1)[1].replace("_", " ").title(), **attributes}}
