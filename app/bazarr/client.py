"""Thin client for Bazarr's API (https://wiki.bazarr.media/API/Using-the-API/)
-- subtitle management for Radarr/Sonarr libraries. Header-based API key
auth (X-API-KEY), same convention as this codebase's other integrations,
though Bazarr's own API is less exhaustively covered by the same
scrutiny as Radarr/Sonarr's here -- if the header name or response
shape ever turns out to differ, this is the one file to adjust.

search_wanted_subtitles() (a hardening pass) runs Bazarr's own built-in
scheduled task by name (POST /api/system/tasks?taskid=...) rather than
searching one item at a time -- Bazarr's per-item search endpoints
(POST /api/movies/subtitles, /api/episodes/subtitles) need a specific
provider/language selection this codebase doesn't have enough verified
detail on yet, so this sticks to the one whole-library action that's
simple enough to be confident about: the same task Bazarr's own UI runs
on its "search wanted" button.
"""

import httpx

from app.core import patience


SEARCHES = {"wanted_search_missing_subtitles_series": "shows", "wanted_search_missing_subtitles_movies": "films"}


def _languages(row: dict) -> list[str]:
    return [str(s.get("name") or s.get("code2")) if isinstance(s, dict) else str(s) for s in row.get("missing_subtitles") or []]


class BazarrClient:
    def __init__(
        self, base_url: str, api_key: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._client = patience.PatientClient(called="Bazarr",
            base_url=base_url.rstrip("/"), timeout=timeout, headers={"X-API-KEY": api_key}, transport=transport
        )

    def wanted_movies(self) -> list[dict]:
        response = self._client.get("/api/movies/wanted")
        response.raise_for_status()
        return [
            {"title": r.get("title"), "missing_subtitles": _languages(r)}
            for r in (response.json().get("data") or [])
        ]

    def wanted_episodes(self) -> list[dict]:
        response = self._client.get("/api/episodes/wanted")
        response.raise_for_status()
        return [
            {
                "series_title": r.get("seriesTitle"),
                "episode": r.get("episode_number"),   # "2x5"
                "episode_title": r.get("episodeTitle"),
                "missing_subtitles": _languages(r),
            }
            for r in (response.json().get("data") or [])
        ]

    def search_wanted_subtitles(self) -> dict:
        """Bazarr's own "search for missing subtitles" tasks, one for episodes and one for films. It says yes to any task
        name, one that doesn't exist included, so the ones it has are read first."""
        response = self._client.get("/api/system/tasks")
        response.raise_for_status()
        has = {t.get("job_id") for t in response.json().get("data") or []}
        started = [name for name in SEARCHES if name in has]
        if not started:
            raise ValueError("Bazarr has no search for missing subtitles. Check that Sonarr or Radarr is connected in Bazarr.")
        for name in started:
            self._client.post("/api/system/tasks", params={"taskid": name}).raise_for_status()
        return {"triggered": True, "for": [SEARCHES[name] for name in started]}

    def close(self) -> None:
        self._client.close()
