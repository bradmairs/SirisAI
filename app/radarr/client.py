"""Thin client for Radarr's v3 API (https://radarr.video/docs/api/) --
movie collection management. Same Servarr-family API shape as Sonarr
(app/sonarr/client.py): X-Api-Key header auth, /api/v3/* REST resources,
POST /api/v3/command to trigger background work.

lookup_movie()/list_root_folders()/list_quality_profiles()/add_movie()/
delete_movie()/calendar() (a hardening pass) are the "bigger, more
consequential action" this file's original docstring deliberately
deferred -- see app/plugins/builtin/radarr.py for the tool-level
CONFIRM_REQUIRED gating on add/delete.
"""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx

from app.core import patience
from app.core.clock import get_zone


def usual(rows: list[dict], profiles: list[dict], folders: list[dict]) -> tuple[int, str] | None:
    """The quality profile and root folder used most, or the first there is; None when neither is set up."""
    known, roots = [p["id"] for p in profiles], [str(f["path"]) for f in folders if f.get("path")]
    if not known or not roots:
        return None
    profile = Counter(r["qualityProfileId"] for r in rows if r.get("qualityProfileId") in known).most_common(1)
    kept: Counter[str] = Counter()
    for r in rows:
        at = str(r.get("path") or r.get("rootFolderPath") or "")
        inside = [root for root in roots if at.rstrip("/") == root.rstrip("/") or at.startswith(root.rstrip("/") + "/")]
        if inside:
            kept[max(inside, key=len)] += 1
    return profile[0][0] if profile else known[0], kept.most_common(1)[0][0] if kept else roots[0]


def days(timezone: str, ahead: int) -> tuple[str, str]:
    """From midnight where you live to the end of that many days on, as the calendar takes them (UTC)."""
    zone = get_zone(timezone)
    today = datetime.now(zone).date()
    return tuple(datetime(d.year, d.month, d.day, tzinfo=zone).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") for d in (today, today + timedelta(days=ahead + 1)))  # type: ignore[return-value]


def pages(client: httpx.Client, path: str, params: dict) -> list[dict]:
    """Every record: they come 10 at a time unless asked for more."""
    rows: list[dict] = []
    for page in range(1, 11):
        response = client.get(path, params={**params, "page": page, "pageSize": 200})
        response.raise_for_status()
        body = response.json()
        got = body.get("records") or []
        rows += got
        if len(got) < 200 or len(rows) >= (body.get("totalRecords") or 0):
            break
    return rows


_PLAIN = (
    (r"no files found are eligible|no video files", "there's nothing in it that can be used"),
    (r"stalled", "nobody is sharing it at the moment"),
    (r"not an? (?:quality |custom format )?upgrade|not a (?:quality|custom format) upgrade", "the copy you have is as good or better"),
    (r"sample", "it's only a sample"),
    (r"unable to parse|unable to determine", "it can't tell what the file is"),
    (r"matched to (?:series|movie) by id|manual import required", "it isn't sure it's the right one, so it wants you to import it by hand"),
    (r"password", "it's locked with a password"),
    (r"dangerous|executable|potentially", "the file looks unsafe"),
    (r"path does not exist|not a valid local path|remote path mapping|access to the path", "it can't get to the folder it was saved in"),
    (r"not enough (?:free )?space|disk full|no space", "there isn't enough space"),
    (r"unpack|repair|par2|missing articles|incomplete", "the download is damaged"),
)


def trouble(row: dict) -> str | None:
    """Why a download is stuck, in plain words; None when it's fine. One that finished but can't be filed still says
    "completed": what's wrong is only in its messages."""
    state, status = str(row.get("trackedDownloadState") or "").lower(), str(row.get("status") or "").lower()
    if status == "downloadclientunavailable":
        return "the download program isn't answering"
    said = [str(row.get("errorMessage") or ""), *(str(m) for s in row.get("statusMessages") or [] for m in (s.get("messages") or []))]
    said = [s for s in said if s.strip()]
    if str(row.get("trackedDownloadStatus") or "ok").lower() == "ok" and state not in ("importblocked", "failed", "failedpending") and status not in ("warning", "failed") and not row.get("errorMessage"):
        return None
    for pattern, plain in _PLAIN:
        if any(re.search(pattern, s, re.I) for s in said):
            return plain
    return said[0][:160].rstrip(".") if said else "the download failed" if "fail" in status + state else "it doesn't say why"


class RadarrClient:
    def __init__(
        self, base_url: str, api_key: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None, timezone: str = "UTC"
    ) -> None:
        self._timezone = timezone
        self._client = patience.PatientClient(quick=lambda r: r.method == "GET" and not r.url.path.endswith("/lookup"), called="Radarr",
            base_url=base_url.rstrip("/"), timeout=timeout, headers={"X-Api-Key": api_key}, transport=transport
        )

    def list_movies(self) -> list[dict]:
        response = self._client.get("/api/v3/movie")
        response.raise_for_status()
        return [
            {
                "id": m["id"],
                "title": m.get("title"),
                "year": m.get("year"),
                "monitored": m.get("monitored"),
                "has_file": m.get("hasFile"),
                "status": m.get("status"),
            }
            for m in response.json()
        ]

    def queue(self) -> list[dict]:
        rows = pages(self._client, "/api/v3/queue", {"includeMovie": "true"})
        return [
            {
                "id": r.get("id"),  # needed by remove_queue_item()
                "movie_id": r.get("movieId"),
                "title": r.get("title"),
                "status": r.get("status"),
                "timeleft": r.get("timeleft"),
                "size": r.get("size"),
                "sizeleft": r.get("sizeleft"),
                "name": (r.get("movie") or {}).get("title"),
                "download_id": r.get("downloadId"),   # a whole season is one download, with a row for each episode
                "problem": trouble(r),
            }
            for r in rows
        ]

    def search_movie(self, movie_id: int) -> dict:
        """Triggers a background search for one movie -- fire-and-forget,
        same as Sonarr's search_series(): the command is queued, not run
        synchronously, so this returns the queued command's own status,
        not a "found it" result."""
        response = self._client.post("/api/v3/command", json={"name": "MoviesSearch", "movieIds": [movie_id]})
        response.raise_for_status()
        return response.json()

    def lookup_movie(self, term: str) -> list[dict]:
        """Searches TMDB (via Radarr's own proxy for it) for candidates to
        add -- not a library search, nothing here has to already exist in
        Radarr. The result's tmdb_id/title feed directly into add_movie()."""
        response = self._client.get("/api/v3/movie/lookup", params={"term": term})
        response.raise_for_status()
        return [
            {"tmdb_id": m.get("tmdbId"), "title": m.get("title"), "year": m.get("year"), "overview": m.get("overview")}
            for m in response.json()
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

    def usual(self) -> tuple[int, str] | None:
        """(quality profile id, root folder) most of the library has, so a film added by name goes where the others are."""
        response = self._client.get("/api/v3/movie")
        response.raise_for_status()
        return usual(response.json(), self.list_quality_profiles(), self.list_root_folders())

    def add_movie(
        self,
        tmdb_id: int,
        title: str,
        quality_profile_id: int,
        root_folder_path: str,
        monitored: bool = True,
        search_now: bool = True,
    ) -> dict:
        payload = {
            "tmdbId": tmdb_id,
            "title": title,
            "qualityProfileId": quality_profile_id,
            "rootFolderPath": root_folder_path,
            "monitored": monitored,
            "addOptions": {"searchForMovie": search_now},
        }
        response = self._client.post("/api/v3/movie", json=payload)
        response.raise_for_status()
        added = response.json()
        return {
            "id": added.get("id"),
            "title": added.get("title"),
            "year": added.get("year"),
            "monitored": added.get("monitored"),
        }

    def delete_movie(self, movie_id: int, delete_files: bool = False) -> dict:
        response = self._client.delete(
            f"/api/v3/movie/{movie_id}", params={"deleteFiles": "true" if delete_files else "false"}
        )
        response.raise_for_status()
        return {"deleted": True, "movie_id": movie_id, "files_deleted": delete_files}

    def calendar(self, days_ahead: int = 7) -> list[dict]:
        start, end = days(self._timezone, days_ahead)
        response = self._client.get("/api/v3/calendar", params={"start": start, "end": end})
        response.raise_for_status()
        return [
            {
                "title": m.get("title"),
                "in_cinemas": m.get("inCinemas"),
                "physical_release": m.get("physicalRelease"),
                "digital_release": m.get("digitalRelease"),
            }
            for m in response.json()
        ]

    def remove_queue_item(self, queue_id: int, blocklist: bool = False) -> dict:
        """Removes one item from the download queue -- e.g. a stuck or
        errored download -- using its id from queue(). `blocklist` also
        tells Radarr not to grab that same release again."""
        response = self._client.delete(
            f"/api/v3/queue/{queue_id}",
            params={"removeFromClient": "true", "blocklist": "true" if blocklist else "false"},
        )
        response.raise_for_status()
        return {"removed": True, "queue_id": queue_id, "blocklisted": blocklist}

    def close(self) -> None:
        self._client.close()
