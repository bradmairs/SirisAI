"""Client for Cleanuparr, which removes stalled and unwanted downloads for the *arr apps. Checked against its source
(Cleanuparr.Api/Controllers, December 2026)."""

import httpx

from app.core import patience


class CleanuparrClient:
    def __init__(
        self, base_url: str, api_key: str, timeout: float = 10.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._client = patience.PatientClient(called="Cleanuparr",
            base_url=base_url.rstrip("/"), timeout=timeout, headers={"X-Api-Key": api_key}, transport=transport
        )

    def health(self) -> dict:
        response = self._client.get("/health")
        response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            return response.json()
        return {"status": response.text.strip() or "ok"}

    def done(self, days: int = 7) -> dict:
        """What it did in that many days. Dry runs aren't counted: nothing was removed."""
        response = self._client.get("/api/v2/stats", params={"hours": max(1, min(8760, int(days) * 24))})
        response.raise_for_status()
        stats = response.json()

        def part(name: str) -> dict:
            return stats.get(name) or {}

        return {
            "days": days,
            "removed": part("removals").get("total") or 0,
            "removed_because": {k: n for k, n in (part("removals").get("byReason") or {}).items() if n},
            "finished_and_tidied": part("cleaned").get("total") or 0,
            "recovered_by_themselves": part("strikes").get("recovered") or 0,
            "searched_again": part("searches").get("total") or 0,
            "replacements_found": part("searches").get("grabbed") or 0,
        }

    def close(self) -> None:
        self._client.close()
