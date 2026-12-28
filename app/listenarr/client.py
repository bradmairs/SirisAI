"""Client for Listenarr, the audiobook manager. Checked against its source (listenarr.api/Features, December 2026): it
isn't one of the *arr family's servers, so there's no system/status or queue where those keep them.
"""

import httpx

from app.core import patience


class ListenarrClient:
    def __init__(
        self, base_url: str, api_key: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._client = patience.PatientClient(called="Listenarr",
            base_url=base_url.rstrip("/"), timeout=timeout, headers={"X-Api-Key": api_key}, transport=transport
        )

    def _get(self, path: str) -> object:
        response = self._client.get(f"/api/v1/{path}")
        response.raise_for_status()
        return response.json()

    def system_status(self) -> dict:
        info = self._get("system/info")
        info = info if isinstance(info, dict) else {}
        return {"version": info.get("version"), "uptime": info.get("uptime"), "started": info.get("startTime")}

    def queue(self) -> list[dict]:
        found = self._get("download/queue")
        return [
            {
                "title": r.get("title"),
                "author": r.get("author"),
                "status": r.get("status"),
                "progress_percent": r.get("progress"),
                "seconds_left": r.get("eta"),
                "problem": r.get("errorMessage") or None,
            }
            for r in ((found.get("items") if isinstance(found, dict) else None) or [])
        ]

    def library(self) -> list[dict]:
        """Every audiobook on the list, and whether it's here."""
        found = self._get("library")
        return [
            {
                "title": b.get("title"),
                "authors": b.get("authors") or [],
                "series": b.get("series"),
                "here": bool(b.get("fileCount") or b.get("filePath")),
                "wanted": bool(b.get("wanted")),
                "added": b.get("added"),
            }
            for b in (found if isinstance(found, list) else [])
        ]

    def close(self) -> None:
        self._client.close()
