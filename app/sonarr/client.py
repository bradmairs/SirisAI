"""Thin client for Sonarr's v3 API (https://sonarr.tv/docs/api/) -- TV
collection management. Same Servarr-family API shape as Radarr
(app/radarr/client.py): X-Api-Key header auth, /api/v3/* REST resources,
POST /api/v3/command to trigger background work.

lookup_series()/list_root_folders()/list_quality_profiles()/add_series()/
delete_series()/calendar() (a hardening pass) mirror Radarr's own
additions -- see app/plugins/builtin/sonarr.py for the tool-level
CONFIRM_REQUIRED gating on add/delete. Episode-level monitoring (e.g.
"only get season 2") isn't built here -- search_series() already
searches every monitored episode of a series, which covers the common
"get me this show" ask; per-episode granularity is a separate, smaller
feature this milestone doesn't need.
"""

from datetime import datetime

import httpx

from app.core import patience
from app.core.clock import get_zone
from app.radarr.client import days, pages, trouble, usual


class SonarrClient:
    def __init__(
        self, base_url: str, api_key: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None, timezone: str = "UTC"
    ) -> None:
        self._timezone = timezone
        self._client = patience.PatientClient(quick=lambda r: r.method == "GET" and not r.url.path.endswith("/lookup"), called="Sonarr",
            base_url=base_url.rstrip("/"), timeout=timeout, headers={"X-Api-Key": api_key}, transport=transport
        )

    def list_series(self) -> list[dict]:
        response = self._client.get("/api/v3/series")
        response.raise_for_status()
        return [
            {
                "id": s["id"],
                "title": s.get("title"),
                "year": s.get("year"),
                "monitored": s.get("monitored"),
                "status": s.get("status"),
            }
            for s in response.json()
        ]

    def queue(self) -> list[dict]:
        rows = pages(self._client, "/api/v3/queue", {"includeSeries": "true", "includeEpisode": "true"})
        return [
            {
                "id": r.get("id"),  # needed by remove_queue_item()
                "series_id": r.get("seriesId"),
                "title": r.get("title"),
                "status": r.get("status"),
                "timeleft": r.get("timeleft"),
                "size": r.get("size"),
                "sizeleft": r.get("sizeleft"),
                "show": (r.get("series") or {}).get("title"),
                "season": r.get("seasonNumber"),
                "episode": (r.get("episode") or {}).get("episodeNumber"),
                "download_id": r.get("downloadId"),   # a whole season is one download, with a row for each episode
                "problem": trouble(r),
            }
            for r in rows
        ]

    def search_series(self, series_id: int) -> dict:
        """Triggers a background search for every monitored episode of one
        series -- fire-and-forget, same as Radarr's search_movie(): the
        command is queued, not run synchronously."""
        response = self._client.post("/api/v3/command", json={"name": "SeriesSearch", "seriesId": series_id})
        response.raise_for_status()
        return response.json()

    def seasons(self, series_id: int) -> list[dict]:
        """Each season (specials left out): how many of its episodes are out, how many are here, and whether it's wanted."""
        response = self._client.get(f"/api/v3/series/{series_id}")
        response.raise_for_status()
        out = []
        for season in response.json().get("seasons") or []:
            if not season.get("seasonNumber"):
                continue
            stats = season.get("statistics") or {}
            total = stats.get("totalEpisodeCount") or 0
            # Unaired episodes aren't missing. Sonarr counts the aired ones only while the season is monitored.
            aired = stats.get("episodeCount") if season.get("monitored") and stats.get("episodeCount") is not None else total
            out.append({"season": season["seasonNumber"], "have": stats.get("episodeFileCount") or 0, "aired": aired, "total": total, "monitored": bool(season.get("monitored"))})
        return sorted(out, key=lambda s: s["season"])

    def search_season(self, series_id: int, season: int) -> dict:
        """Looks for one season, asking Sonarr to follow it first: it doesn't keep what it isn't following."""
        response = self._client.get(f"/api/v3/series/{series_id}")
        response.raise_for_status()
        series = response.json()
        wanted = next((s for s in series.get("seasons") or [] if s.get("seasonNumber") == season), None)
        if wanted is None:
            raise ValueError(f"{series.get('title') or 'That show'} has no season {season}.")
        if not (wanted.get("monitored") and series.get("monitored")):
            wanted["monitored"] = series["monitored"] = True
            self._client.put(f"/api/v3/series/{series_id}", json=series).raise_for_status()
        response = self._client.post("/api/v3/command", json={"name": "SeasonSearch", "seriesId": series_id, "seasonNumber": season})
        response.raise_for_status()
        return response.json()

    def usual(self) -> tuple[int, str] | None:
        """(quality profile id, root folder) most of the shows have."""
        response = self._client.get("/api/v3/series")
        response.raise_for_status()
        return usual(response.json(), self.list_quality_profiles(), self.list_root_folders())

    def lookup_series(self, term: str) -> list[dict]:
        """Searches TVDB (via Sonarr's own proxy for it) for candidates to
        add -- not a library search. The result's tvdb_id/title feed
        directly into add_series()."""
        response = self._client.get("/api/v3/series/lookup", params={"term": term})
        response.raise_for_status()
        return [
            {"tvdb_id": s.get("tvdbId"), "title": s.get("title"), "year": s.get("year"), "overview": s.get("overview")}
            for s in response.json()
        ]

    def list_root_folders(self) -> list[dict]:
        response = self._client.get("/api/v3/rootfolder")
        response.raise_for_status()
        return [
            {
                "id": f["id"],
                "path": f.get("path"),
                "free_space_gb": round(f["freeSpace"] / 1e9, 1) if f.get("freeSpace") is not None else None,
            }
            for f in response.json()
        ]

    def list_quality_profiles(self) -> list[dict]:
        response = self._client.get("/api/v3/qualityprofile")
        response.raise_for_status()
        return [{"id": p["id"], "name": p.get("name")} for p in response.json()]

    def add_series(
        self,
        tvdb_id: int,
        title: str,
        quality_profile_id: int,
        root_folder_path: str,
        monitored: bool = True,
        search_now: bool = True,
    ) -> dict:
        payload = {
            "tvdbId": tvdb_id,
            "title": title,
            "qualityProfileId": quality_profile_id,
            "rootFolderPath": root_folder_path,
            "monitored": monitored,
            "seasonFolder": True,
            "addOptions": {"searchForMissingEpisodes": search_now},
        }
        response = self._client.post("/api/v3/series", json=payload)
        response.raise_for_status()
        added = response.json()
        return {
            "id": added.get("id"),
            "title": added.get("title"),
            "year": added.get("year"),
            "monitored": added.get("monitored"),
        }

    def delete_series(self, series_id: int, delete_files: bool = False) -> dict:
        response = self._client.delete(
            f"/api/v3/series/{series_id}", params={"deleteFiles": "true" if delete_files else "false"}
        )
        response.raise_for_status()
        return {"deleted": True, "series_id": series_id, "files_deleted": delete_files}

    def calendar(self, days_ahead: int = 7) -> list[dict]:
        start, end = days(self._timezone, days_ahead)
        response = self._client.get("/api/v3/calendar", params={"start": start, "end": end, "includeSeries": "true"})
        response.raise_for_status()
        return [
            {
                "series_title": (e.get("series") or {}).get("title"),
                "episode_title": e.get("title"),
                "season_number": e.get("seasonNumber"),
                "episode_number": e.get("episodeNumber"),
                **self._airs(e),
                "here": bool(e.get("hasFile")),
            }
            for e in response.json()
        ]

    def _airs(self, episode: dict) -> dict:
        """The day it's on here. `airDate` is the day where it's made: Monday night in New York is Tuesday in Melbourne."""
        try:
            at = datetime.fromisoformat(str(episode.get("airDateUtc")).replace("Z", "+00:00")).astimezone(get_zone(self._timezone))
        except ValueError:
            return {"air_date": episode.get("airDate"), "airs_at": None}
        return {"air_date": at.date().isoformat(), "airs_at": at.isoformat()}

    def remove_queue_item(self, queue_id: int, blocklist: bool = False) -> dict:
        """Removes one item from the download queue -- e.g. a stuck or
        errored download -- using its id from queue(). `blocklist` also
        tells Sonarr not to grab that same release again."""
        response = self._client.delete(
            f"/api/v3/queue/{queue_id}",
            params={"removeFromClient": "true", "blocklist": "true" if blocklist else "false"},
        )
        response.raise_for_status()
        return {"removed": True, "queue_id": queue_id, "blocklisted": blocklist}

    def series_seasons(self) -> list[dict]:
        """Every series with its seasons and what's on disk (7.27): for "you finished
        season 4 and season 5 isn't here"."""
        response = self._client.get("/api/v3/series")
        response.raise_for_status()
        out = []
        for s in response.json():
            seasons = []
            for season in s.get("seasons") or []:
                stats = season.get("statistics") or {}
                seasons.append({
                    "season": season.get("seasonNumber"),
                    "monitored": bool(season.get("monitored")),
                    "files": stats.get("episodeFileCount", 0),
                    "episodes": stats.get("totalEpisodeCount", 0),
                    "aired": bool(stats.get("previousAiring")),
                })
            out.append({"id": s["id"], "title": s.get("title"), "seasons": seasons})
        return out

    def get_season(self, series_id: int, season: int) -> dict:
        """Monitor one season and search for it (7.27) -- the "get season 5" ask."""
        response = self._client.get(f"/api/v3/series/{series_id}")
        response.raise_for_status()
        series = response.json()
        series["monitored"] = True
        for entry in series.get("seasons") or []:
            if entry.get("seasonNumber") == season:
                entry["monitored"] = True
        self._client.put(f"/api/v3/series/{series_id}", json=series).raise_for_status()
        command = self._client.post("/api/v3/command", json={"name": "SeasonSearch", "seriesId": series_id, "seasonNumber": season})
        command.raise_for_status()
        return {"series_id": series_id, "season": season, "searching": True}

    def close(self) -> None:
        self._client.close()
