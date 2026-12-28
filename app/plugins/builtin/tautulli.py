"""Tautulli tools -- Plex activity/history, via app/tautulli/client.py.
Registered only when SIRISAI_TAUTULLI_BASE_URL and SIRISAI_TAUTULLI_API_KEY
are both set. Generate an API key under Tautulli's Settings -> Web
Interface -> API.

home_stats is READ, same as the other listing tools here. terminate_session
(a hardening pass) is CONFIRM_REQUIRED -- unlike everything else in this
file, it has a real, immediate effect on another person's Plex playback,
not just a query.
"""

import re
from collections.abc import Callable
from typing import Any

from app.core import identity
from app.core.user_context import get_turn_question
from app.plugins.base import Tool, ToolPermission, ToolVerification
from app.tautulli.client import TautulliClient


_ABOUT_ME = re.compile(r"\b(?:have|did|do|was|am|had|should|could|can) i\b|\bi(?:'ve| have| was| am|'m)\b|\bmy (?:own |recent |latest |last |plex |most )*"
                       r"(?:plex|watch\w*|viewing|history|streams?|shows?|movies?)\b", re.I)


def _asked_about_me(who: str, named: list[str]) -> bool:
    """4.58.2: "What have I watched?" is about the user whoever's account the model passed: after learning that Dom's is
    dominique814 it passed that. Not when the question names the person too ("has Dom seen what I watched?")."""
    question = get_turn_question().replace("\u2019", "'")
    if not _ABOUT_ME.search(question):
        return False
    words = set(re.findall(r"[a-z0-9]+", question.lower()))
    people = {w for n in (who, *named) for w in re.findall(r"[a-z0-9]+", n.lower()) if len(w) > 2}
    # "Dom" for dominique814: a word of the question that starts a name counts as naming them.
    return not any(p.startswith(w) or w.startswith(p) for p in people for w in words if len(w) > 2)


class _Mine:
    """Resolves user="me" to your Tautulli accounts (app/core/identity.py)."""

    _client: TautulliClient

    def _init_me(self, client: TautulliClient, my_username: "str | Callable[[], str]") -> None:
        self._client = client
        # 6.76: read when asked, so a change on the Settings page applies at once.
        self._my_username = my_username if callable(my_username) else (lambda: my_username)

    def _mine(self) -> tuple[str, list[int]]:
        """Your Plex accounts: the configured names (usernames, display names or emails), else the server's owner."""
        names = [n.strip() for n in (self._my_username() or "").split(",") if n.strip()]
        if names:
            return ", ".join(names), self._client.find_user_ids(names)
        owner = self._client.owner_user_id()
        if owner is None:
            raise ValueError("I don't know your Plex username: set it under Your accounts (plex=...).")
        return self._client.owner_username() or "you", [owner]


def _person(client: TautulliClient, who: str) -> tuple[list[int], list[str], dict | None]:
    """4.48.1: (user ids, names, or a reply to give back) for a person by the name Brad calls them."""
    found = client.find_people(who)
    if found:
        return [f["user_id"] for f in found], [f["name"] for f in found], None
    try:
        everyone = sorted({u.get("friendly_name") or u.get("username") for u in client.get_users() if u.get("friendly_name") or u.get("username")})
    except Exception:  # noqa: BLE001
        everyone = []
    return [], [], {"user": who, "found": False, "error": f"Nobody on Plex is called '{who}'.", "people_on_plex": everyone}


_PERSON = ("'me' for the user's own; or a person by the name the user calls them (Dom, Ryan, Dad & Mum: a first name, "
           "nickname or close spelling is enough) or their Plex username. Omit for everyone.")


class TautulliCurrentActivityTool(_Mine, Tool):
    name = "tautulli_current_activity"
    description = (
        "List what's currently streaming on Plex right now, per Tautulli -- title, who, state, progress. "
        "Pass user when asking about one person ('what's Dom watching?'): 'me' for the user's own streams."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {"user": {"type": "string", "description": _PERSON}},
        "required": [],
    }

    def __init__(self, client: TautulliClient, my_username: "str | Callable[[], str]" = "") -> None:
        self._init_me(client, my_username)

    def run(self, user: str | None = None, **kwargs: Any) -> Any:
        sessions = self._client.current_activity()
        who = (user or "").strip()
        if who.lower() in ("", "all", "everyone", "anyone"):
            return sessions
        if not identity.is_me(who):   # 4.48.1: someone by name
            ids, names, missing = _person(self._client, who)
            if missing:
                return missing
            return {"user": ", ".join(names), "streams": [s for s in sessions if s.get("user_id") is not None and int(s["user_id"]) in ids]}
        who, ids = self._mine()
        names = [n.strip() for n in who.split(",")]
        return [s for s in sessions if (s.get("user_id") is not None and int(s["user_id"]) in ids) or identity.matches(s.get("user"), names)]



def _count(value: Any, default: int = 10) -> int:
    try:
        return max(1, min(int(value), 100))
    except (TypeError, ValueError):
        return default


class TautulliRecentHistoryTool(_Mine, Tool):
    name = "tautulli_recent_history"
    description = (
        "List recent Plex playback history (who watched what, and when, newest first) from Tautulli. Always pass "
        "user when the question is about one person: 'me' for the user's own ('what have I watched'), or the person's "
        "name ('what did Dom watch last?' is user='Dom'). Leave it out only for everyone on the server."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "length": {
                "type": "integer",
                "description": "How many recent history entries to return. Defaults to 10.",
            },
            "user": {"type": "string", "description": _PERSON},
        },
        "required": [],
    }

    def __init__(self, client: TautulliClient, my_username: str | Callable[[], str] = "") -> None:
        self._init_me(client, my_username)

    def run(self, length: int = 10, user: str | None = None, **kwargs: Any) -> Any:
        length = _count(length)   # 4.48: "5" from the model broke the slice (15 failures in 30 days)
        who = (user or "").strip()
        if who.lower() in ("", "all", "everyone", "anyone"):
            return self._client.recent_history(length=length)
        if identity.is_me(who):  # 6.7: the user's own, not the whole household's
            who, ids = self._mine()
            if ids:
                return {"user": who, "history": self._client.recent_history(length=length, user_ids=ids)}
            who = who.split(",")[0].strip()  # no account matched: ask Tautulli by name
        # 4.48: someone by the name the user calls them ("Dom" is dominique814): asking Tautulli for the username
        # "Dom" found nothing, and SirisAI said Dom hadn't watched anything. 4.48.1: close spellings too, and a name
        # nobody has says so (with who is on Plex) instead of an empty history read as "watched nothing".
        ids, names, missing = _person(self._client, who)
        if _asked_about_me(who, names):
            return self.run(length=length, user="me")
        if missing:
            return missing
        rows = self._client.recent_history(length=length, user_ids=ids)
        return {"user": ", ".join(names), "history": rows,
                **({} if rows else {"note": f"{', '.join(names)} hasn't watched anything Tautulli has recorded."})}


class TautulliWatchedTool(_Mine, Tool):
    name = "tautulli_watched"
    description = ("Whether someone has watched one film or show on Plex, when, and how far they got ('have I seen Dune?', 'when did Dom last watch The Office?', 'what episode am I up to?'). "
                   "Newest first. It covers only what was played on this Plex server.")
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {"title": {"type": "string"}, "user": {"type": "string", "description": _PERSON}}, "required": ["title"]}

    def __init__(self, client: TautulliClient, my_username: str | Callable[[], str] = "") -> None:
        self._init_me(client, my_username)

    def run(self, title: str = "", user: str | None = "me", **kwargs: Any) -> Any:
        who, ids = (user or "").strip(), None
        if not title.strip():
            raise ValueError("Say which film or show.")
        if identity.is_me(who):
            who, ids = self._mine()
            if not ids:
                raise ValueError("I couldn't find your account in Tautulli: check your Plex username under Your accounts.")
        elif who and who.lower() not in ("all", "everyone", "anyone"):
            ids, names, missing = _person(self._client, who)
            if missing:
                return missing
            who = ", ".join(names)
        rows = self._client.plays_of(title.strip(), ids)
        return {"title": title.strip(), "user": who or "everyone", "times": sum(1 for r in rows if r["finished"]), "episodes": len({(r.get("season"), r.get("episode")) for r in rows if r.get("show")}), "plays": rows[:12]}


class TautulliHomeStatsTool(_Mine, Tool):
    name = "tautulli_home_stats"
    description = (
        "Get Tautulli's home-page stats: most-watched movies/shows, most active users, and similar "
        "categories, over a recent time range."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "days": {
                "type": "integer",
                "description": "How many days back to summarize. Defaults to 30.",
            },
            "count": {
                "type": "integer",
                "description": "How many rows per category. Defaults to 5.",
            },
            "user": {"type": "string", "description": _PERSON},
        },
        "required": [],
    }

    def __init__(self, client: TautulliClient, my_username: "str | Callable[[], str]" = "") -> None:
        self._init_me(client, my_username)

    def run(self, days: int = 30, count: int = 5, user: str | None = None, **kwargs: Any) -> Any:
        days, count = _count(days, 30), _count(count, 5)
        who = (user or "").strip()
        if identity.is_me(who):  # 7.17: "my most watched"
            who, ids = self._mine()
            if ids:
                return {"user": who, "stats": self._client.home_stats(days=days, count=count, user_id=ids[0])}
        elif who and who.lower() not in ("all", "everyone", "anyone"):   # 4.48.1: someone by name
            ids, names, missing = _person(self._client, who)
            if missing:
                return missing
            return {"user": ", ".join(names), "stats": self._client.home_stats(days=days, count=count, user_id=ids[0])}
        return self._client.home_stats(days=days, count=count)


class TautulliTerminateSessionTool(Tool):
    name = "tautulli_terminate_session"
    description = (
        "Stop a currently-playing Plex stream, using its session_id from tautulli_current_activity. "
        "Interrupts whoever's watching -- use only when actually asked to stop a stream."
    )
    permission = ToolPermission.CONFIRM_REQUIRED
    parameters = {
        "type": "object",
        "properties": {
            "session_id": {
                "type": "string",
                "description": "The session to stop, from tautulli_current_activity.",
            },
            "message": {
                "type": "string",
                "description": "Optional message shown to the user in their Plex client.",
            },
        },
        "required": ["session_id"],
    }

    def __init__(self, client: TautulliClient) -> None:
        self._client = client

    def run(self, session_id: str = "", message: str = "", **kwargs: Any) -> Any:
        return self._client.terminate_session(session_id, message=message)

    def verify(self, arguments: dict[str, Any], result: Any) -> ToolVerification:
        """Same "the API call not raising doesn't prove it happened" gap
        this codebase's other verify()s close: Tautulli's own
        terminate_session call is a fire-and-forget request relayed to
        Plex, and the actual player client is what has to honor it --
        a network hiccup or an unresponsive client can leave the stream
        still playing even though Tautulli accepted the command.
        Re-checks current_activity() for the same session_id."""
        session_id = arguments.get("session_id")
        if not session_id:
            raise NotImplementedError(
                f"{self.name} does not support verify without a session_id"
            )

        if any(
            s.get("session_id") == session_id for s in self._client.current_activity()
        ):
            return ToolVerification(
                verified=False, detail=f"Session {session_id} is still active."
            )
        return ToolVerification(
            verified=True, detail=f"Session {session_id} confirmed no longer active."
        )


class TautulliGetUsersTool(Tool):
    name = "tautulli_get_users"
    description = "List Plex users Tautulli has ever seen on this server -- who has access, not who's watching now."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: TautulliClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        return self._client.get_users()


class TautulliGetLibrariesTool(Tool):
    name = "tautulli_get_libraries"
    description = "Get per-library item counts from Tautulli (e.g. how many movies/shows in each library)."
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: TautulliClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        return self._client.get_libraries()
