"""Thin client for Frigate's REST API
(https://docs.frigate.video/integrations/api/) -- a self-hosted NVR with
local object detection. This is SirisAI's first real vision integration:
everything else in this codebase reasons over text/state from other
services, never over what a camera actually saw.

Built from Frigate's own published API docs (well-documented, unlike
Cleanuparr/Listenarr's guessed surfaces -- closer to UniFi's tier: a real
spec, just no live camera hardware here to confirm the exact response
shape against). Deliberately read-only and deliberately narrow: two
endpoints (camera list, recent detection events) rather than Frigate's
full surface (recordings, live MSE/WebRTC streams, review items, model
config) -- those need a real instance to confirm are worth building
against before guessing at their shape, the same restraint this
codebase's other least-verified integrations already use.

No arm/disarm concept here on purpose -- Frigate itself has none (it
always detects); "should this trigger a notification/automation" is a
Home Assistant/NotificationManager-side decision, not something to fake
up in this client.

Unlike every other header-auth integration here, `api_key` is optional:
Frigate has no built-in API authentication in a typical self-hosted setup
(its own docs recommend a reverse-proxy in front of it for that) --
sent as a bearer token when given, for the setups that do put one there,
but SirisAI works against an unauthenticated instance too, so this is
gated on `base_url` alone (app/core/siris.py), not on both being set like
every api-key-required integration.
"""

from datetime import UTC, datetime
from typing import Any

import httpx

from app.core import patience


_LIGHT = {"include_thumbnails": 0}   # a picture inside every event otherwise
_PAGE = 300


class FrigateClient:
    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = patience.PatientClient(called="Frigate",
            base_url=self._base_url, timeout=timeout, headers=headers, transport=transport
        )

    def list_cameras(self) -> list[dict]:
        """Configured cameras, from Frigate's own config -- not a
        detection query, so this works even for a camera with zero
        recent activity."""
        response = self._client.get("/api/config")
        response.raise_for_status()
        cameras = (response.json().get("cameras") or {})
        return [
            {"name": name, "enabled": (cfg or {}).get("enabled", True)}
            for name, cfg in cameras.items()
        ]

    def recent_events(
        self, camera: str | None = None, label: str | None = None, limit: int = 10
    ) -> list[dict]:
        """Recent detection events (a person, car, package, ...), newest
        first -- Frigate's own default ordering. `snapshot_url`/
        `clip_url` are built here rather than left as the raw booleans
        Frigate returns (`has_snapshot`/`has_clip`), so a caller gets a
        link straight to the image/video instead of having to know
        Frigate's URL shape itself; None when that particular event has
        neither."""
        params: dict[str, Any] = {"limit": limit, **_LIGHT}
        if camera:
            params["camera"] = camera
        if label:
            params["label"] = label
        response = self._client.get("/api/events", params=params)
        response.raise_for_status()
        return [
            {
                "id": event.get("id"),
                "camera": event.get("camera"),
                "label": event.get("label"),
                "zones": (event.get("zones") or []),
                "top_score": event.get("top_score") or (event.get("data") or {}).get("top_score") or (event.get("data") or {}).get("score"),   # it moved to data in 0.13
                "start_time": _to_iso(event.get("start_time")),
                "end_time": _to_iso(event.get("end_time")),
                "snapshot_url": (
                    f"{self._base_url}/api/events/{event['id']}/snapshot.jpg"
                    if event.get("has_snapshot")
                    else None
                ),
                "clip_url": (
                    f"{self._base_url}/api/events/{event['id']}/clip.mp4"
                    if event.get("has_clip")
                    else None
                ),
            }
            for event in response.json()
        ]

    def events_since(self, after: datetime, most: int = 3000) -> list[dict]:
        """Every detection event since `after`, oldest first, for the camera
        digest (app/household/cameras.py): what was seen, where, any
        sub-label (a recognised face, a courier from Frigate+), and Frigate's
        own description when generative AI is on. Frigate gives the newest
        first, so a busy day is read back a page at a time."""
        rows: list[dict] = []
        params: dict[str, Any] = {"after": after.timestamp(), "limit": _PAGE, **_LIGHT}
        while len(rows) < most:
            response = self._client.get("/api/events", params=params)
            response.raise_for_status()
            page = response.json()
            seen = {r.get("id") for r in rows}
            new = [e for e in page if e.get("id") not in seen]
            rows += new
            starts = [e["start_time"] for e in page if e.get("start_time")]
            if len(page) < _PAGE or not new or not starts:
                break
            params["before"] = min(starts) + 0.001   # one that started at the same moment isn't lost
        out = []
        for event in rows:
            sub = event.get("sub_label")
            out.append(
                {
                    "id": event.get("id"),
                    "camera": event.get("camera"),
                    "label": event.get("label"),
                    "sub_label": sub[0] if isinstance(sub, list) and sub else sub,
                    "zones": (event.get("zones") or []),
                    "start_time": _to_iso(event.get("start_time")),
                    "description": ((event.get("data") or {}).get("description") or "").strip() or None,
                }
            )
        return sorted(out, key=lambda e: e["start_time"] or "")

    def latest_snapshot(self, camera: str, height: int = 720) -> bytes:
        """The camera's current frame as a JPEG (Frigate's /api/<camera>/latest.jpg)."""
        response = self._client.get(f"/api/{camera}/latest.jpg", params={"h": height, "height": height})
        response.raise_for_status()
        return response.content

    def event_snapshot(self, event_id: str) -> bytes:
        """The saved snapshot for one detection event."""
        response = self._client.get(f"/api/events/{event_id}/snapshot.jpg")
        response.raise_for_status()
        return response.content

    def close(self) -> None:
        self._client.close()


def _to_iso(unix_timestamp: float | None) -> str | None:
    """Frigate reports event times as Unix timestamps (seconds); every
    other timestamp this codebase returns to a caller is ISO 8601, so
    this converts rather than leaking Frigate's own raw number format."""
    if unix_timestamp is None:
        return None
    return datetime.fromtimestamp(unix_timestamp, tz=UTC).isoformat()
