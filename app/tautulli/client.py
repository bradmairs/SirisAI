"""Thin client for Tautulli's API (https://github.com/Tautulli/Tautulli/wiki/Tautulli-API-Reference)
-- a Plex activity/history companion, not a replacement for Plex itself
(see app/plex/client.py, which this reads alongside, not instead of).

Auth and every command go through one endpoint (`/api/v2`) with `apikey`
and `cmd` as query params, unlike the header-based auth every other
integration here uses -- Tautulli's own API shape, not a deviation from
this codebase's convention.
"""

import re
from typing import Any

import httpx

from app.core import patience


def _working(s: dict[str, Any]) -> dict[str, Any]:
    """What a stream asks of the server (4.113.0): converted or played as it is, how fast, on what, and from where."""
    try:
        speed: float | None = float(s.get("transcode_speed") or 0) or None
    except (TypeError, ValueError):
        speed = None
    found = {"decision": s.get("transcode_decision"), "speed": speed, "player": s.get("player"), "where": s.get("location")}
    return {k: v for k, v in found.items() if v}


class TautulliClient:
    def __init__(
        self, base_url: str, api_key: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._api_key = api_key
        self._client = patience.PatientClient(called="Tautulli", base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    def _call(self, cmd: str, **params: Any) -> Any:
        try:
            response = self._client.get("/api/v2", params={"apikey": self._api_key, "cmd": cmd, **params})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            # 4.27.1: httpx puts the whole URL in its message, and Tautulli's key is in the URL. The message can reach
            # the model, the audit log and the inbox, so the key is taken out of it.
            raise RuntimeError(str(exc).replace(self._api_key, "<key>") if self._api_key else str(exc)) from None
        answer = response.json().get("response") or {}
        if answer.get("result") == "error":   # 4.65.0: its data is empty then, which read as "nobody watched anything"
            raise RuntimeError(f"Tautulli refused that: {answer.get('message') or 'no reason given'}".replace(self._api_key or "\0", "<key>"))
        return answer.get("data") or {}

    def current_activity(self) -> list[dict]:
        sessions = (self._call("get_activity").get("sessions") or [])
        return [
            {
                "session_id": s.get("session_id"),  # needed by terminate_session()
                "title": s.get("full_title"),
                "user": s.get("user"),
                "name": s.get("friendly_name") or s.get("user"),
                "user_id": s.get("user_id"),
                "state": s.get("state"),
                "progress_percent": s.get("progress_percent"),
                **_working(s),
            }
            for s in sessions
        ]

    def recent_history(self, length: int = 10, user: str | None = None, user_ids: list[int] | None = None) -> list[dict]:
        """`user` (a Plex username) narrows it to what that person watched (6.7). `user_ids`
        (6.76) narrows it to those Tautulli users, one account or several, newest first."""
        if user_ids:
            rows: list[dict] = []
            for uid in user_ids:
                rows += (self._call("get_history", length=length, user_id=uid).get("data") or [])
            rows.sort(key=lambda r: r.get("date") or 0, reverse=True)
            rows = rows[: int(length)]
        else:
            params: dict[str, Any] = {"length": length}
            if user:
                params["user"] = user
            rows = (self._call("get_history", **params).get("data") or [])
        out = []
        for r in rows:
            # 4.48.1: the name Brad calls them in Tautulli ("Dom"), beside the Plex username ("dominique814").
            row = {"title": r.get("full_title"), "user": r.get("user"), "name": r.get("friendly_name") or r.get("user"), "date": r.get("date")}
            if r.get("media_type") == "episode":  # 7.27: which show, season and episode
                row.update({"show": r.get("grandparent_title"), "season": r.get("parent_media_index"), "episode": r.get("media_index")})
            out.append(row)
        return out

    def plays_of(self, title: str, user_ids: list[int] | None = None, length: int = 500) -> list[dict]:
        """Every play of one film or show, newest first (4.129.0). Tautulli's search also looks at the player and
        the person, and finds the words anywhere, so the title is held to what was asked for here."""
        def plain(text: Any) -> str:
            return re.sub(r"^(?:the|a|an) ", "", " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower().replace("'", "").replace("&", " and "))))

        wanted = plain(title)
        who = {"user_id": ",".join(map(str, user_ids))} if user_ids else {}
        words = max(re.findall(r"[\w]+", title), key=len, default=title)   # one word of it, so "Mr & Mrs Smith" finds "Mr. and Mrs. Smith"
        rows = [r for r in self._call("get_history", length=length, search=words, **who).get("data") or [] if r.get("media_type") in ("movie", "episode")]
        named = [(plain(r.get("grandparent_title") if r["media_type"] == "episode" else r.get("title") or r.get("full_title")), r) for r in rows]
        hits = [r for n, r in named if n == wanted]
        if not hits:   # "Dune" for "Dune: Part Two", when it can only be one
            near = {n for n, _ in named if n.startswith(f"{wanted} ")}
            hits = [r for n, r in named if n in near] if len(near) == 1 else []
        out = []
        for r in sorted(hits, key=lambda r: r.get("date") or 0, reverse=True):
            episode = r["media_type"] == "episode"
            out.append({"title": r.get("full_title"), "date": r.get("date"), "finished": float(r.get("watched_status") or 0) >= 1, "percent": int(r.get("percent_complete") or 0), "name": r.get("friendly_name") or r.get("user"),
                        **({"show": r.get("grandparent_title"), "season": r.get("parent_media_index"), "episode": r.get("media_index"), "episode_title": r.get("title")} if episode else {"title": r.get("title") or r.get("full_title")})})
        return out

    def home_stats(self, days: int = 30, count: int = 5, user_id: int | None = None) -> list[dict]:
        """Tautulli's own home-page stat cards (most watched movies/shows,
        most active users, ...) -- one entry per category, each with its
        own `rows`. `stat_title` is kept alongside the raw `stat_id`
        (e.g. "top_movies") since it's the human-readable label Tautulli
        itself uses for the same category."""
        extra = {"user_id": user_id} if user_id is not None else {}  # 7.17: one person's stats
        categories = self._call("get_home_stats", time_range=days, stats_count=count, **extra)
        return [
            {"stat_id": c.get("stat_id"), "title": c.get("stat_title"), "rows": (c.get("rows") or [])}
            for c in categories
        ]

    def terminate_session(self, session_id: str, message: str = "") -> dict:
        """Stops a currently-playing Plex stream -- consequential (it
        interrupts whoever's watching), gated CONFIRM_REQUIRED at the tool
        level (app/plugins/builtin/tautulli.py). `message` is shown to the
        user in Plex's client as the reason, if given."""
        self._call("terminate_session", session_id=session_id, message=message)
        return {"terminated": True, "session_id": session_id}

    def find_user_ids_loosely(self, name: str) -> list[int]:
        """4.48: the Tautulli users a first name or nickname points at: "Dom" is dominique814 (Dom), "Sam" is
        "Sam & Duffy". A word of the display name or username that starts with it, 3 letters or more."""
        wanted = name.strip().lower()
        if len(wanted) < 3:
            return []
        found: list[int] = []
        for u in self._call("get_users") or []:
            words = " ".join(str(u.get(k) or "") for k in ("friendly_name", "username")).lower()
            words = "".join(ch if ch.isalnum() else " " for ch in words).split()
            if any(w.startswith(wanted) for w in words) and u.get("user_id") is not None:
                found.append(int(u["user_id"]))
        return found

    def find_people(self, name: str) -> list[dict]:
        """4.48.1: the Tautulli users a name points at, best match first, as {"user_id", "name"}.

        In order, stopping at the first that finds anyone: the display name (Tautulli's "friendly name", what
        Brad calls them: Dom, Ryan, Dad & Mum), username or email exactly; a whole word of it ("Vy"); a word of the
        display name or username that starts with it ("Mum" is "Dad & Mum", "Rosie" is rosiem433); then a close spelling of a word
        ("Mikhael" is "Mikael & Lavina", "Jonno" is "Jono and Mariah")."""
        import difflib

        wanted = " ".join(name.strip().lower().split())
        if not wanted:
            return []
        users = [u for u in self._call("get_users") or [] if u.get("user_id") is not None]

        def words(u: dict) -> list[str]:
            text = " ".join(str(u.get(k) or "") for k in ("friendly_name", "username")).lower()
            return [w for w in "".join(ch if ch.isalnum() else " " for ch in text).split() if w not in ("and",)]

        def exact(u: dict) -> bool:
            email = str(u.get("email") or "").lower()
            return wanted in {str(u.get("friendly_name") or "").lower(), str(u.get("username") or "").lower(), email, email.split("@")[0]} - {""}

        asked = [w for w in "".join(ch if ch.isalnum() else " " for ch in wanted).split() if w != "and"]

        def word(u: dict) -> bool:   # whole words of the name, however short ("Vy", "Gatsby and Vy" for "Gatsby & Vy")
            have = words(u)
            return bool(asked) and all(w in have for w in asked)

        def starts(u: dict) -> bool:
            return len(wanted) >= 3 and any(w.startswith(wanted) for w in words(u))

        def close(u: dict) -> bool:
            # a misspelling keeps its first letter: "Terry" is Terrie, but "Sarah" isn't Mariah
            return len(wanted) >= 4 and any(w[:1] == wanted[:1] and difflib.SequenceMatcher(None, wanted, w).ratio() >= 0.72 for w in words(u))

        for test in (exact, word, starts, close):
            found = [u for u in users if test(u)]
            if found:
                return [{"user_id": int(u["user_id"]), "name": u.get("friendly_name") or u.get("username")} for u in found]
        return []

    def get_users(self) -> list[dict]:
        """Plex users Tautulli has ever seen -- who's on the server, not
        who's watching right now (current_activity() is that)."""
        users = self._call("get_users")
        return [
            {"user_id": u.get("user_id"), "username": u.get("username"), "friendly_name": u.get("friendly_name")}
            for u in users
        ]

    def find_user_ids(self, names: list[str]) -> list[int]:
        """The Tautulli user ids whose username, display name or email (or the part before
        its @) is one of `names`, ignoring case (6.76): "Brad" and "bradm" can be one person."""
        wanted = {n.strip().lower() for n in names if n.strip()}
        found: list[int] = []
        for u in self._call("get_users") or []:
            email = str(u.get("email") or "").lower()
            keys = {str(u.get("username") or "").lower(), str(u.get("friendly_name") or "").lower(), email, email.split("@")[0]}
            if wanted & (keys - {""}) and u.get("user_id") is not None and int(u["user_id"]) not in found:
                found.append(int(u["user_id"]))
        return found

    def owner_user_id(self) -> int | None:
        """The Plex server owner's Tautulli user id (6.76)."""
        for u in self._call("get_users") or []:
            if str(u.get("is_admin")) in ("1", "True", "true") and u.get("user_id") is not None:
                return int(u["user_id"])
        return None

    def owner_username(self) -> str | None:
        """The Plex server owner's username (Tautulli marks them admin): "me" when no
        SIRISAI_PLEX_USERNAME is set."""
        for u in self._call("get_users") or []:
            if str(u.get("is_admin")) in ("1", "True", "true"):
                return u.get("username")
        return None

    def get_libraries(self) -> list[dict]:
        """Per-library item counts, distinct from PlexLibrarySectionsTool
        (app/plugins/builtin/plex.py), which just lists section names --
        this is Tautulli's own tracked stats about each one."""
        libraries = self._call("get_libraries")
        return [
            {
                "section_id": lib.get("section_id"),
                "name": lib.get("section_name"),
                "type": lib.get("section_type"),
                "count": lib.get("count"),
            }
            for lib in libraries
        ]

    def close(self) -> None:
        self._client.close()
