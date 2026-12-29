"""A film or show's facts (4.134.0): how long it runs, what it's about, how it's rated and who's in it.

Radarr and Sonarr keep these for everything in the library, so no website and no model is needed. The list tools leave them
out: nine hundred plots would fill the model's reading.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.siris import SirisAI


def plain(title: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"^(?:the|a|an) ", "", re.sub(r"\s*\(\d{4}\)$", "", str(title).lower().replace("&", "and").replace("'", "")))).split())


def _rating(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    for site, name in (("imdb", "IMDb"), ("tmdb", "TMDb")):
        if isinstance(raw.get(site), dict) and raw[site].get("value"):
            return {"score": round(float(raw[site]["value"]), 1), "site": name, "votes": raw[site].get("votes") or 0}
    return {"score": round(float(raw["value"]), 1), "site": None, "votes": raw.get("votes") or 0} if raw.get("value") else None


def facts(row: dict[str, Any], kind: str) -> dict[str, Any]:
    return {"title": row.get("title"), "year": row.get("year") or None, "kind": kind, "minutes": row.get("runtime") or None, "about": row.get("overview") or None, "rating": _rating(row.get("ratings")),
            "genres": [str(g) for g in row.get("genres") or []][:4], "have": bool(row.get("hasFile")) if kind == "film" else bool((row.get("statistics") or {}).get("episodeFileCount")),
            "seasons": len([s for s in row.get("seasons") or [] if s.get("seasonNumber")]) or None if kind == "show" else None, "ended": str(row.get("status") or "").lower() == "ended" if kind == "show" else None}


def library(siris: "SirisAI", title: str) -> list[tuple[str, Any, dict[str, Any]]]:
    """(kind, client, row) for each one in the library called exactly that."""
    wanted, out = plain(title), []
    for kind, client, path in (("film", getattr(siris, "_radarr_client", None), "/api/v3/movie"), ("show", getattr(siris, "_sonarr_client", None), "/api/v3/series")):
        if client is None or not wanted:
            continue
        response = client._client.get(path)  # noqa: SLF001
        response.raise_for_status()
        out += [(kind, client, r) for r in response.json() if isinstance(r, dict) and plain(r.get("title") or "") == wanted]
    return out


def known(siris: "SirisAI", title: str) -> bool:
    """Is it the name of something in the library? "How long is the drive?" asks too, so the names are kept for ten minutes
    and a Radarr that's away answers no, rather than holding up a question that has nothing to do with it."""
    at, names = getattr(siris, "_library_titles", (0.0, frozenset()))
    if time.monotonic() - at > 600 or not at:
        found = set()
        for client, path in ((getattr(siris, "_radarr_client", None), "/api/v3/movie"), (getattr(siris, "_sonarr_client", None), "/api/v3/series")):
            try:
                if client is not None:
                    response = client._client.get(path, timeout=4.0)  # noqa: SLF001
                    response.raise_for_status()
                    found |= {plain(r.get("title") or "") for r in response.json() if isinstance(r, dict)}
            except Exception:  # noqa: BLE001 - away: its films can't be told from anything else for now
                continue
        names = frozenset(found - {""})
        siris._library_titles = (time.monotonic(), names)  # type: ignore[attr-defined]  # noqa: SLF001
    return plain(title) in names


def look(siris: "SirisAI", title: str, kind: str | None = None) -> dict[str, Any]:
    """The library's one; else what Radarr or Sonarr can find by that exact name: the one most people have rated, when a
    film and a show share it, or only the `kind` asked for (NEXT_VERSION)."""
    only = kind if kind in ("film", "show") else None
    hits = [h for h in library(siris, title) if only in (None, h[0])]
    if hits:
        kind, client, row = max(hits, key=lambda h: (bool(facts(h[2], h[0])["have"]), h[2].get("year") or 0))
        found = {**facts(row, kind), "in_library": True}
        if kind == "film":
            try:
                response = client._client.get("/api/v3/credit", params={"movieId": row["id"]})  # noqa: SLF001
                response.raise_for_status()
                people = [p for p in response.json() if isinstance(p, dict) and p.get("personName")]
                found["cast"] = [{"name": p["personName"], "as": p.get("character") or None} for p in sorted((p for p in people if p.get("type") == "cast"), key=lambda p: p.get("order") or 0)[:6]]
                found["director"] = next((p["personName"] for p in people if str(p.get("job") or "").lower() == "director"), None)
            except Exception:  # noqa: BLE001 - the rest is still worth having
                found["cast"] = []
        return found
    wanted, same, away = plain(title), [], None
    for kind, client, path in (("film", getattr(siris, "_radarr_client", None), "/api/v3/movie/lookup"), ("show", getattr(siris, "_sonarr_client", None), "/api/v3/series/lookup")):
        if client is None or only not in (None, kind):
            continue
        try:
            response = client._client.get(path, params={"term": title})  # noqa: SLF001
            response.raise_for_status()
            same += [(kind, r) for r in response.json() if isinstance(r, dict) and plain(r.get("title") or "") == wanted]
        except Exception as exc:  # noqa: BLE001 - the other one may still know it
            away = exc
    if same:
        kind, row = max(same, key=lambda s: (_rating(s[1].get("ratings")) or {}).get("votes") or 0)
        return {**facts(row, kind), "in_library": False}
    if away is not None:
        raise away
    return {"title": title, "error": f"I couldn't find {f'a {only}' if only else 'anything'} called {title}."}


__all__ = ["facts", "known", "library", "look", "plain"]
