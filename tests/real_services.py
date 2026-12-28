"""Pretend services that answer as the real ones do, from their source as read in December 2026: the addresses they
have (404 for any other), what they leave out unless asked, and the shape of what comes back. A pretend service that
said yes to anything is how several of these never worked for real and nobody knew.
"""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs

import httpx


def _dt(text: str) -> datetime:
    at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return at if at.tzinfo else at.replace(tzinfo=UTC)


class Real:
    """Each `GET /path` or `POST /path` in `routes`; what was asked is in `asked`."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str, dict[str, Any]]] = []
        self.routes: dict[str, Callable[[dict[str, Any]], Any]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json

        sent: dict[str, Any] = dict(request.url.params)
        if request.content:
            kind = request.headers.get("content-type", "")
            sent |= json.loads(request.content) if "json" in kind else {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.asked.append((request.method, request.url.path, sent))
        for route, answer in self.routes.items():
            method, path = route.split(" ", 1)
            if method == request.method and re.fullmatch(path, request.url.path):
                body = answer(sent)
                return body if isinstance(body, httpx.Response) else httpx.Response(204) if body is None else httpx.Response(200, json=body)
        return httpx.Response(404, json={"message": "NotFound"})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


class Arr(Real):
    """Radarr or Sonarr: a page is 10 unless asked, and only what's between two moments is on the calendar."""

    def __init__(self, kind: str, queue: list[dict[str, Any]] | None = None, calendar: list[dict[str, Any]] | None = None, library: list[dict[str, Any]] | None = None) -> None:
        super().__init__()
        self.queue, self.calendar, self.film = queue or [], calendar or [], kind == "radarr"
        self.routes = {"GET /api/v3/queue": self._queue, "GET /api/v3/calendar": self._calendar, f"GET /api/v3/{'movie' if self.film else 'series'}": lambda p: library or [],
                       r"DELETE /api/v3/queue/\d+": self._drop}

    def _queue(self, p: dict[str, Any]) -> dict[str, Any]:
        size, page = int(p.get("pageSize", 10)), int(p.get("page", 1))
        left_out = {k for k, ask in (("movie", "includeMovie"), ("series", "includeSeries"), ("episode", "includeEpisode")) if p.get(ask) != "true"}
        rows = [{k: v for k, v in r.items() if k not in left_out} for r in self.queue]
        return {"page": page, "pageSize": size, "totalRecords": len(rows), "records": rows[(page - 1) * size: page * size]}

    def _drop(self, p: dict[str, Any]) -> dict[str, Any]:
        gone = int(self.asked[-1][1].rsplit("/", 1)[1])
        self.queue = [r for r in self.queue if r["id"] != gone]
        return {}

    def _calendar(self, p: dict[str, Any]) -> list[dict[str, Any]]:
        start, end = _dt(p["start"]), _dt(p["end"])
        dates = ("inCinemas", "digitalRelease", "physicalRelease") if self.film else ("airDateUtc",)
        rows = [r for r in self.calendar if any(r.get(d) and start <= _dt(r[d]) <= end for d in dates)]
        return rows if self.film or p.get("includeSeries") == "true" else [{k: v for k, v in r.items() if k != "series"} for r in rows]


class Bazarr(Real):
    """It says 204 to any task name at all; only a real one does anything."""

    TASKS = ("update_series", "update_movies", "wanted_search_missing_subtitles_series", "wanted_search_missing_subtitles_movies", "upgrade_subtitles")

    def __init__(self, films: list[dict[str, Any]] | None = None, episodes: list[dict[str, Any]] | None = None, tasks: tuple[str, ...] = TASKS) -> None:
        super().__init__()
        self.ran: list[str] = []
        self.routes = {"GET /api/movies/wanted": lambda p: {"data": films or [], "total": len(films or [])}, "GET /api/episodes/wanted": lambda p: {"data": episodes or [], "total": len(episodes or [])},
                       "GET /api/system/tasks": lambda p: {"data": [{"job_id": t, "name": t} for t in tasks]}, "POST /api/system/tasks": lambda p: self.ran.append(p["taskid"]) if p["taskid"] in tasks else None}


class Listenarr(Real):
    def __init__(self, items: list[dict[str, Any]] | None = None, library: list[dict[str, Any]] | None = None) -> None:
        super().__init__()
        self.routes = {"GET /api/v1/system/info": lambda p: {"version": "0.4.1", "operatingSystem": "Linux", "uptime": "3d 2h", "startTime": "2026-12-25T01:00:00Z"},
                       "GET /api/v1/download/queue": lambda p: {"items": items or [], "clients": [], "hasStaleData": False}, "GET /api/v1/library": lambda p: library or []}


class Cleanuparr(Real):
    def __init__(self, **stats: Any) -> None:
        super().__init__()
        empty = {"events": {"total": 0}, "strikes": {"total": 0, "byType": {}, "recovered": 0}, "removals": {"total": 0, "byReason": {}}, "cleaned": {"total": 0, "byReason": {}},
                 "searches": {"total": 0, "completed": 0, "failed": 0, "grabbed": 0, "byReason": {}}}
        self.routes = {"GET /health": lambda p: {"status": "healthy"}, "GET /api/v2/stats": lambda p: {**empty, **stats, "timeframeHours": int(p.get("hours", 168))}}


class Frigate(Real):
    """Newest first, 100 unless asked, a picture in each unless told not to, and the score inside `data`."""

    def __init__(self, events: list[dict[str, Any]] | None = None) -> None:
        super().__init__()
        self.events = events or []
        self.routes = {"GET /api/config": lambda p: {"cameras": {"front_door": {"enabled": True}}}, "GET /api/events": self._events}

    def _events(self, p: dict[str, Any]) -> list[dict[str, Any]]:
        rows = [e for e in self.events if float(p.get("after", 0)) < e["start_time"] < float(p.get("before", 9e12)) and p.get("label", e["label"]) == e["label"] and p.get("camera", e["camera"]) == e["camera"]]
        rows.sort(key=lambda e: -e["start_time"])
        base = {"zones": [], "end_time": None, "has_clip": True, "has_snapshot": True, "sub_label": None, "top_score": None, "data": {"score": 0.7, "top_score": 0.83}}
        return [{**base, **({"thumbnail": "x" * 9000} if int(p.get("include_thumbnails", 1)) else {}), **e} for e in rows[: int(p.get("limit", 100))]]


class Unifi(Real):
    """A blocked client isn't connected, so it's only in the classic list. The Integration API has no block at all."""

    def __init__(self, clients: list[dict[str, Any]], known: list[dict[str, Any]] | None = None, network: int = 9, view_only: bool = False) -> None:
        super().__init__()
        self.clients, self.known, self.blocked = clients, known or [], {c["mac"] for c in known or [] if c.get("blocked")}
        self.threats: list[dict[str, Any]] = []
        classic, site = "/proxy/network/api/s/default", "/proxy/network/integration/v1/sites"
        self.routes = {
            f"GET {site}": lambda p: {"data": [{"id": "site-1", "internalReference": "default", "name": "Default"}]},
            f"GET {site}/site-1/clients": lambda p: {"totalCount": len(self._on()), "data": self._on()},
            f"GET {classic}/rest/user": lambda p: {"data": [{**c, "blocked": c["mac"] in self.blocked} for c in [*({"mac": c["macAddress"].lower(), "name": c["name"]} for c in self.clients), *self.known]]},
            f"POST {classic}/cmd/stamgr": lambda p: httpx.Response(403, json={"meta": {"rc": "error", "msg": "api.err.NoPermission"}}) if view_only else self._command(p),
            f"POST {classic}/stat/ips/event": lambda p: {"data": []} if network < 11 else httpx.Response(404, json={"meta": {"rc": "error", "msg": "api.err.NotFound"}}),
        }
        if network >= 9:
            self.routes["POST /proxy/network/v2/api/site/default/system-log/threat-alert"] = lambda p: {"data": [t for t in self.threats if p["timestampFrom"] <= t["timestamp"] <= p["timestampTo"]]}

    def _on(self) -> list[dict[str, Any]]:
        return [c for c in self.clients if c["macAddress"].lower() not in self.blocked]

    def _command(self, p: dict[str, Any]) -> dict[str, Any]:
        {"block-sta": self.blocked.add, "unblock-sta": self.blocked.discard, "kick-sta": lambda mac: None}[p["cmd"]](p["mac"])
        return {"meta": {"rc": "ok"}, "data": []}


class Synology(Real):
    """Its errors come with a 200. Nothing is answered without a session, and nothing about storage to anyone but an admin."""

    def __init__(self, storage: dict[str, Any] | None = None, tasks: list[dict[str, Any]] | None = None, admin: bool = True, password: str = "p", hyper_backup: bool = True) -> None:
        super().__init__()
        self.storage, self.tasks, self.admin, self.password, self.hyper_backup, self.sid = storage or {}, tasks or [], admin, password, hyper_backup, ""
        self.routes = {"POST /webapi/entry.cgi": self._entry, "GET /webapi/entry.cgi": self._entry}

    def _entry(self, p: dict[str, Any]) -> dict[str, Any]:
        def no(code: int) -> dict[str, Any]:
            return {"success": False, "error": {"code": code}}

        what = (p["api"], p["method"])
        if what == ("SYNO.API.Auth", "login"):
            if p.get("passwd") != self.password:
                return no(400)
            self.sid = "sid-1"
            return {"success": True, "data": {"sid": self.sid}}
        if not self.sid or p.get("_sid") != self.sid:
            return no(119)
        if what == ("SYNO.API.Auth", "logout"):
            self.sid = ""
            return {"success": True}
        if what == ("SYNO.DSM.Info", "getinfo"):
            return {"success": True, "data": {"model": "DS920+", "serial": "S", "ram": 8192, "temperature": 41, "temperature_warn": False, "uptime": 864000, "version": "72806", "version_string": "DSM 7.2.2-72806"}}
        if what == ("SYNO.Storage.CGI.Storage", "load_info"):
            return {"success": True, "data": self.storage} if self.admin else no(105)
        if p["api"] == "SYNO.Backup.Task" and self.hyper_backup:
            if not self.admin:
                return no(105)
            if p["method"] == "list":
                return {"success": True, "data": {"task_list": [{"task_id": t["task_id"], "name": t["name"], "type": "image:image_local"} for t in self.tasks], "total": len(self.tasks), "is_restoring": False}}
            if p["method"] == "status":
                task = next(t for t in self.tasks if str(t["task_id"]) == p["task_id"])
                return {"success": True, "data": {k: v for k, v in task.items() if k in ("task_id", "state", "status") or k in p.get("additional", "")}}
        return no(102)
