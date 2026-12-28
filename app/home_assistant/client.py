"""Thin REST client for Home Assistant
(https://developers.home-assistant.io/docs/api/rest/).

Synchronous on purpose: `Tool.run()` is a synchronous interface (see
app/plugins/base.py) and these are cheap, local-network requests, so there's
no need to bridge async/sync just for this.

`create_automation()` (milestone 54) and `delete_automation()` (a
hardening pass) are the two methods here that aren't on the documented
REST API page above -- there's no public endpoint to persist or remove
an automation. Both use Home Assistant's config-editor API
(`/api/config/automation/config/<id>`, the same endpoint the frontend's
own automation editor calls), which takes the same bearer-token auth as
everything else here and is widely used by community tooling, but isn't
part of the officially documented REST surface -- confirm it against a
real instance before relying on it (see the README's milestone 54
writeup for exactly what is and isn't verified). An automation's id
(needed by delete_automation) is exposed as the `id` attribute on its
entity's state -- `get_state("automation.some_slug")` already surfaces
it, no separate lookup method needed.
"""

import re
import time
from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

import httpx

from app.core import patience


CONNECT_RETRIES = 3

# One sentence asked for the state of the whole house up to sixteen times (4.130.0), a megabyte each in a big one.
# While a turn is being answered the last reading is used again for a moment, until something is changed. Everything
# else (watching, checking) reads it afresh.
KEEP_SECONDS = 3.0
AFTER_A_CHANGE = 15.0
_turn: ContextVar[dict[int, tuple[float, list[dict]]] | None] = ContextVar("ha_states_this_turn", default=None)
STATES_SECONDS = 6.0   # in a turn somebody is waiting for; all its states take a few hundredths of a second


@contextmanager
def one_reading() -> Iterator[None]:
    token = _turn.set({})
    try:
        with patience.turn():
            yield
    finally:
        _turn.reset(token)


def _reads(request: httpx.Request) -> bool:
    return request.method == "GET" and re.search(r"/api/(?:states|services|config|$)", request.url.path) is not None


class HomeAssistantRefused(httpx.HTTPStatusError):
    """It said why: "Provided temperature 40 is not valid. Accepted range is 7 to 35"."""


def _said(response: httpx.Response) -> str:
    try:
        found = response.json()
    except ValueError:
        return ""
    return str(found.get("message") or "").strip() if isinstance(found, dict) else ""


def _check(response: httpx.Response) -> None:
    if response.status_code in (400, 500) and (why := _said(response)):
        raise HomeAssistantRefused(f"Home Assistant said no: {why[:300]}", request=response.request, response=response)
    response.raise_for_status()


class HomeAssistantClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None) -> None:
        # 4.31.0: a connection that can't be made is tried again (up to 3 more
        # times, with a short backoff). 13 of 18 Home Assistant failures in a
        # fortnight were "[Errno 113] No route to host" on the first call after
        # an idle spell (the 7 am briefing's to-do lists, wind down), while
        # calls a moment later worked: the Pi is slow to answer the network's
        # address lookup after a quiet spell. Nothing reached Home Assistant,
        # so retrying is safe even for commands.
        self._client = patience.PatientClient(
            quick=_reads,
            called="Home Assistant",
            most=None,
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={"Authorization": f"Bearer {token}"},
            transport=transport if transport is not None else httpx.HTTPTransport(retries=CONNECT_RETRIES),
        )
        self._patience = timeout
        self._services: tuple[float, dict[str, list[str]]] | None = None
        self._changed = 0.0   # when something was last asked of it
        self._client.event_hooks["request"].append(self._asked)

    def _asked(self, request: httpx.Request) -> None:
        if request.method != "GET" and not request.url.path.endswith(("/api/template", "/todo/get_items", "/waze_travel_time/get_travel_times")):
            self._changed = time.monotonic()

    def silent(self) -> httpx.ReadTimeout | None:
        """It didn't answer earlier in this turn."""
        why = self._client.silent()
        return None if why is None else httpx.ReadTimeout(why, request=self._client.build_request("GET", "/api/states"))

    def _states(self) -> list[dict]:
        kept, now = _turn.get(), time.monotonic()
        steady = kept is not None and (not self._changed or now - self._changed > AFTER_A_CHANGE)
        if steady and kept is not None and (last := kept.get(id(self))) and now - last[0] < KEEP_SECONDS:
            rows = last[1]
        else:
            response = self._client.get("/api/states", **({} if kept is None else {"timeout": min(STATES_SECONDS, self._patience)}))
            response.raise_for_status()
            rows = response.json()
            if steady and kept is not None:
                kept[id(self)] = (now, rows)
        # An entity with no attributes or state (4.65.0) no longer fails every list it's in.
        return [{**s, "attributes": dict(s.get("attributes") or {}), "state": s.get("state") or "unknown"} for s in rows]

    def list_states(self, domain: str | None = None) -> list[dict]:
        states = self._states()
        if domain:
            states = [s for s in states if s["entity_id"].startswith(f"{domain}.")]
        return states

    def get_state(self, entity_id: str) -> dict:
        response = self._client.get(f"/api/states/{entity_id}")
        response.raise_for_status()
        return response.json()

    def get_state_or_none(self, entity_id: str) -> dict | None:
        """Like `get_state()`, but returns None instead of raising when
        the entity doesn't exist -- used by HomeAssistantCallServiceTool's
        fuzzy fallback (a user-requested hardening pass) to check
        existence without every call site needing its own try/except
        around a 404."""
        response = self._client.get(f"/api/states/{entity_id}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def list_services(self) -> dict[str, list[str]]:
        """{domain: its services}, kept for five minutes."""
        if self._services is None or time.monotonic() - self._services[0] > 300:
            response = self._client.get("/api/services")
            response.raise_for_status()
            self._services = (time.monotonic(), {str(d["domain"]): list(d.get("services") or {}) for d in response.json()})
        return self._services[1]

    def running(self) -> bool:
        """It has finished starting (4.107.0). It answers well before that, with half its devices missing."""
        response = self._client.get("/api/config")
        response.raise_for_status()
        return str((response.json() or {}).get("state") or "RUNNING").upper() == "RUNNING"

    def call_service(self, domain: str, service: str, entity_id: str | None = None, **service_data: object) -> object:
        """4.125.0, from its own source: it answers only when the service has finished, and carries on when nobody
        waits. A script with a pause in it "took too long", though it was running, so scripts are started without waiting
        and anything else that's slow is said to be still going. It says why it refuses, and that's passed on."""
        payload = dict(service_data)
        if domain == "script" and service not in ("turn_on", "turn_off", "toggle", "reload"):   # script.goodnight waits for its end
            payload = {"entity_id": f"script.{service}", **({"variables": payload} if payload else {})}
            service, entity_id = "turn_on", None
        if entity_id:
            payload["entity_id"] = entity_id
        path = f"/api/services/{domain}/{service}"
        try:
            response = self._client.post(path, json=payload)
        except httpx.ReadTimeout:   # it was sent: asking again would do it twice
            return {"still_running": True}
        if response.status_code == 400 and "requires response" in _said(response):   # one that only answers a question
            response = self._client.post(path, params={"return_response": "true"}, json=payload)
            _check(response)
            return response.json().get("service_response") or {}
        _check(response)
        return response.json()

    def get_todo_items(self, entity_id: str, status: str | None = "needs_action") -> list[dict]:
        """Items on one to-do list. Uses the todo.get_items service's
        response mode (HA 2023.9+), which returns data instead of acting."""
        payload: dict[str, Any] = {"entity_id": entity_id}
        if status:
            payload["status"] = status
        response = self._client.post("/api/services/todo/get_items", params={"return_response": "true"}, json=payload)
        response.raise_for_status()
        body = response.json()
        items = ((body.get("service_response") or {}).get(entity_id) or {}).get("items") or []
        return [
            {"summary": i.get("summary"), "status": i.get("status"), "due": i.get("due"), "description": i.get("description"), **({"uid": i["uid"]} if i.get("uid") else {})}
            for i in items
        ]

    def ask_service(self, domain: str, service: str, data: dict[str, Any], timeout: float = 40.0) -> dict[str, Any]:
        """A service that answers instead of acting (4.85.0, "when to leave")."""
        response = self._client.post(f"/api/services/{domain}/{service}", params={"return_response": "true"}, json=data, timeout=timeout)
        _check(response)
        return response.json().get("service_response") or {}

    def add_todo_item(self, entity_id: str, item: str) -> None:
        self.call_service("todo", "add_item", entity_id=entity_id, item=item)

    def complete_todo_item(self, entity_id: str, item: str) -> None:
        self.call_service("todo", "update_item", entity_id=entity_id, item=self.todo_ref(entity_id, item), status="completed")

    def todo_ref(self, entity_id: str, item: str, status: str = "needs_action") -> str:
        """The id of the item that's still to do (NEXT_VERSION). By its name, Home Assistant takes the first one called that,
        which can be last week's milk, ticked already."""
        try:
            rows = self.get_todo_items(entity_id, status=None)
        except Exception:  # noqa: BLE001 - its name will do
            return item
        if any(r.get("uid") == item for r in rows):
            return item
        return next((str(r["uid"]) for r in rows if r.get("uid") and r.get("summary") == item and (r.get("status") or "needs_action") == status), item)

    def rename_todo_item(self, entity_id: str, item: str, name: str) -> None:
        self.call_service("todo", "update_item", entity_id=entity_id, item=self.todo_ref(entity_id, item), rename=name)

    def remove_todo_item(self, entity_id: str, item: str) -> None:
        self.call_service("todo", "remove_item", entity_id=entity_id, item=self.todo_ref(entity_id, item))

    def list_calendars(self) -> list[dict]:
        response = self._client.get("/api/calendars")
        response.raise_for_status()
        return response.json()

    def get_calendar_events(self, entity_id: str, start: datetime, end: datetime) -> list[dict]:
        response = self._client.get(
            f"/api/calendars/{entity_id}", params={"start": start.isoformat(), "end": end.isoformat()}
        )
        response.raise_for_status()
        return response.json()

    def get_logbook(self, entity_id: str | None = None, since: datetime | None = None, until: datetime | None = None) -> list[dict]:
        """Human-readable "what happened and why" -- state changes AND
        the automation/context that caused them, where Home Assistant
        knows one -- not just current state (`get_state`). `since` omitted
        defaults, per Home Assistant's own API, to the last day. `entity_id`
        can be several, with commas between.

        4.123.0: given a start and no end, Home Assistant answers with
        one day from the start, not everything since. "Now" is always sent."""
        path = "/api/logbook"
        if since is not None:
            path = f"{path}/{since.isoformat()}"
        params = {"entity": entity_id} if entity_id else {}
        if since is not None or until is not None:   # 4.113.0
            params["end_time"] = (until or datetime.now(UTC)).isoformat()
        response = self._client.get(path, params=params or None, timeout=60.0)
        response.raise_for_status()
        return response.json()

    def create_automation(
        self,
        alias: str,
        trigger: list[dict[str, Any]],
        action: list[dict[str, Any]],
        condition: list[dict[str, Any]] | None = None,
        mode: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Creates a new automation and returns Home Assistant's response
        with `automation_id` merged in (not something HA's own response
        includes -- there's no other way to hand the caller back which id
        got used).

        `trigger`/`condition`/`action` are passed through as-is rather
        than validated against Home Assistant's own trigger/condition/
        action schema -- that schema is exactly the kind of thing an LLM
        already knows well from training data (it's extensively
        documented, public YAML), and re-encoding it here as a rigid tool
        schema risks this codebase's own copy drifting from Home
        Assistant's, or missing a trigger/condition/action type this
        codebase's author never thought to include. Home Assistant's own
        config validation is still the real backstop either way -- a
        malformed payload gets rejected by HA, not silently accepted.

        The automation's id is a fresh millisecond timestamp, the same
        convention Home Assistant's own UI uses when you create a new
        automation there -- colliding with an existing one (and silently
        overwriting it) is realistically not going to happen."""
        automation_id = str(int(time.time() * 1000))
        config: dict[str, Any] = {"alias": alias, "trigger": trigger, "action": action}
        if condition:
            config["condition"] = condition
        if mode:
            config["mode"] = mode
        if description:
            config["description"] = description
        response = self._client.post(f"/api/config/automation/config/{automation_id}", json=config)
        if response.status_code >= 400:
            # HA's own message says exactly what's wrong with the config;
            # surface it (a bare "400 Bad Request" gave the model nothing to
            # correct -- found live, 2026-09-26).
            detail = response.text.strip()[:400]
            raise RuntimeError(f"Home Assistant rejected this automation ({response.status_code}): {detail}")
        result = response.json()
        result["automation_id"] = automation_id
        return result

    def get_history(self, entity_id: str, hours: int = 24) -> list[dict]:
        """State-over-time for one entity -- e.g. "how has the temperature
        changed today" -- distinct from get_logbook, which is about
        discrete named events and their cause, not a raw value series."""
        since = datetime.now(UTC) - timedelta(hours=hours)
        response = self._client.get(
            f"/api/history/period/{since.isoformat()}",
            params={"filter_entity_id": entity_id, "end_time": datetime.now(UTC).isoformat()},   # 4.123.0: without it, one day from the start
            timeout=60.0,
        )
        response.raise_for_status()
        series = response.json()
        entries = series[0] if series else []
        return [{"state": e.get("state"), "last_changed": e.get("last_changed")} for e in entries]

    def get_history_many(self, entity_ids: list[str], start: datetime, end: datetime | None = None) -> dict[str, list[tuple[datetime, str]]]:
        """Each entity's (time, state) series between start and end (now, when it's left out), in one
        request (the energy report, app/household/energy.py)."""
        if not entity_ids:
            return {}
        params = {"filter_entity_id": ",".join(entity_ids), "minimal_response": "", "no_attributes": "",
                  "end_time": (end or datetime.now(UTC)).isoformat()}   # 4.123.0: left out, Home Assistant gives one day from the start
        response = self._client.get(f"/api/history/period/{start.isoformat()}", params=params, timeout=60.0)
        response.raise_for_status()
        out: dict[str, list[tuple[datetime, str]]] = {}
        for series in response.json():
            if not series:
                continue
            entity = series[0].get("entity_id")
            points = []
            for entry in series:
                stamp = entry.get("last_changed") or entry.get("last_updated")
                if stamp:
                    points.append((datetime.fromisoformat(stamp.replace("Z", "+00:00")), str(entry.get("state"))))
            out[entity] = points
        return out

    def render_template(self, template: str) -> str:
        """Evaluates a Jinja2 template against Home Assistant's current
        state (https://www.home-assistant.io/docs/configuration/templating/)
        -- read-only: rendering computes a value, it doesn't act on
        anything. Lets a caller ask for something no single existing tool
        returns directly, e.g. an average across several sensors, using
        Home Assistant's own templating instead of this codebase
        reinventing a query language. Unlike every other call here, the
        response is plain rendered text, not JSON."""
        response = self._client.post("/api/template", json={"template": template})
        response.raise_for_status()
        return response.text

    def get_automation(self, automation_id: str) -> dict[str, Any]:
        """4.103.0: one automation as Home Assistant keeps it, to change part of it."""
        response = self._client.get(f"/api/config/automation/config/{automation_id}")
        response.raise_for_status()
        return response.json()

    def save_automation(self, automation_id: str, config: dict[str, Any]) -> dict[str, Any]:
        """The whole of one, over what's there under the same id."""
        response = self._client.post(f"/api/config/automation/config/{automation_id}", json=config)
        if response.status_code >= 400:
            raise RuntimeError(f"Home Assistant rejected this automation ({response.status_code}): {response.text.strip()[:400]}")
        return response.json()

    def delete_automation(self, automation_id: str) -> dict[str, Any]:
        response = self._client.delete(f"/api/config/automation/config/{automation_id}")
        response.raise_for_status()
        return {"deleted": True, "automation_id": automation_id}

    def close(self) -> None:
        self._client.close()
